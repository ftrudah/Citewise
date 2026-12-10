"""The Postgres connection and every write query. Search SQL lives in retrieve.py."""

from uuid import UUID

import psycopg

from citewise import config


def connect() -> psycopg.Connection:
    """Use as `with connect() as conn:`: commits on exit, rolls back on an exception, then closes."""
    if not config.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not set; add it to .env")
    return psycopg.connect(config.DATABASE_URL)


def find_document(conn: psycopg.Connection, owner_id: UUID, content_hash: str) -> UUID | None:
    row = conn.execute(
        "select id from public.documents where owner_id = %s and content_hash = %s",
        (owner_id, content_hash),
    ).fetchone()
    return row[0] if row else None


def insert_document(
    conn: psycopg.Connection, owner_id: UUID, filename: str, content_hash: str, page_count: int
) -> UUID | None:
    """The new document's id, or None when this owner already has a document with this hash."""
    row = conn.execute(
        "insert into public.documents (owner_id, filename, content_hash, page_count)"
        " values (%s, %s, %s, %s)"
        " on conflict (owner_id, content_hash) do nothing returning id",
        (owner_id, filename, content_hash, page_count),
    ).fetchone()
    return row[0] if row else None


def insert_chunks(conn: psycopg.Connection, document_id: UUID, owner_id: UUID, rows: list[tuple]) -> None:
    """`rows` are (page, page_label, chunk_index, content, embedding, embedding_model) tuples."""
    with conn.cursor() as cur:
        cur.executemany(
            "insert into public.chunks"
            " (document_id, owner_id, page, page_label, chunk_index, content, embedding, embedding_model)"
            " values (%s, %s, %s, %s, %s, %s, %s::extensions.vector, %s)",
            [
                (document_id, owner_id, page, label, index, content, _vector_literal(embedding), model)
                for page, label, index, content, embedding, model in rows
            ],
        )


def _vector_literal(values: list[float]) -> str:
    # pgvector's text form instead of the pgvector package (not on the allowlist); checked
    # against the live database in T5 (2026-12-10): 28 rows, all vector_dims = 1024.
    return "[" + ",".join(map(str, values)) + "]"
