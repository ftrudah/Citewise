"""Find the owner's chunks that best match a question. All search SQL lives here."""

from dataclasses import dataclass
from typing import Literal, get_args
from uuid import UUID

import psycopg

from citewise import config, db
from citewise.embeddings import embed_query

Mode = Literal["vector", "keyword", "hybrid"]


@dataclass(frozen=True)
class RetrievedChunk:
    # Field order matches each leg's select list: rows become RetrievedChunk(*row).
    chunk_id: int
    document_id: UUID
    filename: str
    page: int  # 1-based physical position, for opening the PDF
    page_label: str  # the PDF's own label, shown in citations
    content: str  # untrusted PDF text
    score: float  # higher is better; meaning depends on the mode


def retrieve(
    query: str, owner_id: UUID, mode: Mode, k: int = config.TOP_K, *, embed=embed_query, connect=db.connect
) -> list[RetrievedChunk]:
    """At most k of the owner's chunks, best first. Bad input raises ValueError before any call."""
    if not query.strip():
        raise ValueError("query is empty")
    if len(query) > config.MAX_QUERY_CHARS:
        raise ValueError(f"query is over {config.MAX_QUERY_CHARS} characters")
    if "\x00" in query:  # Postgres text rejects NUL, and only after Voyage was paid
        raise ValueError("query contains a NUL character")
    if mode not in get_args(Mode):
        raise ValueError(f"unknown mode {mode!r}")
    if k < 1:
        raise ValueError("k must be at least 1")
    if mode != "vector":
        raise NotImplementedError(f"{mode} mode arrives in a later task")

    vector = embed(query)  # before connecting, so no connection is held during the Voyage call
    with connect() as conn:
        return _vector_leg(conn, vector, owner_id, k)


def _vector_leg(conn: psycopg.Connection, vector: list[float], owner_id: UUID, n: int) -> list[RetrievedChunk]:
    rows = conn.execute(
        "select c.id, c.document_id, d.filename, c.page, c.page_label, c.content,"
        " 1 - (c.embedding <=> %(q)s::extensions.vector) as score"
        " from public.chunks c"
        " join public.documents d on d.id = c.document_id and d.owner_id = c.owner_id"
        " where c.owner_id = %(owner)s"
        " order by c.embedding <=> %(q)s::extensions.vector, c.id"
        " limit %(n)s",
        {"q": db._vector_literal(vector), "owner": owner_id, "n": n},
    ).fetchall()
    return [RetrievedChunk(*row) for row in rows]
