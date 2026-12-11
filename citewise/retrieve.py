"""Find the owner's chunks that best match a question. All search SQL lives here."""

from dataclasses import dataclass, replace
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
    query: str,
    owner_id: UUID,
    mode: Mode,
    k: int = config.TOP_K,
    *,
    any_term: bool = False,
    embed=embed_query,
    connect=db.connect,
) -> list[RetrievedChunk]:
    """At most k of the owner's chunks, best first. Bad input raises ValueError before any call.

    any_term (temporary, T8's AND/OR comparison): keyword matching needs any word, not every word.
    """
    if not query.strip():
        raise ValueError("query is empty")
    if len(query) > config.MAX_QUERY_CHARS:
        raise ValueError(f"query is over {config.MAX_QUERY_CHARS} characters")
    if "\x00" in query:  # Postgres text rejects NUL, and only after Voyage was paid
        raise ValueError("query contains a NUL character")
    try:
        query.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate: psycopg fails on it, after Voyage in hybrid mode
        raise ValueError("query is not valid text") from None
    if mode not in get_args(Mode):
        raise ValueError(f"unknown mode {mode!r}")
    if k < 1:
        raise ValueError("k must be at least 1")
    if mode == "keyword":
        with connect() as conn:
            return _keyword_leg(conn, query, owner_id, k, any_term)

    vector = embed(query)  # before connecting, so no connection is held during the Voyage call
    with connect() as conn:
        if mode == "vector":
            return _vector_leg(conn, vector, owner_id, k)
        n = config.CANDIDATES_PER_LEG
        return rrf([_vector_leg(conn, vector, owner_id, n), _keyword_leg(conn, query, owner_id, n, any_term)], k)


def rrf(legs: list[list[RetrievedChunk]], k: int, rrf_k: int = config.RRF_K) -> list[RetrievedChunk]:
    """Sum 1 / (rrf_k + rank) over the legs (rank from 1); best first, ties by chunk_id; keep k."""
    scores: dict[int, float] = {}
    chunks: dict[int, RetrievedChunk] = {}
    for leg in legs:
        for rank, chunk in enumerate(leg, start=1):
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1 / (rrf_k + rank)
            chunks.setdefault(chunk.chunk_id, chunk)
    best = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:k]
    return [replace(chunks[chunk_id], score=scores[chunk_id]) for chunk_id in best]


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


def _keyword_leg(
    conn: psycopg.Connection, query: str, owner_id: UUID, n: int, any_term: bool = False
) -> list[RetrievedChunk]:
    # Two-argument forms pin the configuration, and a later GIN index can use the same expression.
    rows = conn.execute(
        "select c.id, c.document_id, d.filename, c.page, c.page_label, c.content,"
        " ts_rank_cd(to_tsvector('english', c.content), q) as score"
        " from public.chunks c"
        " join public.documents d on d.id = c.document_id and d.owner_id = c.owner_id,"
        # any_term: OR the parsed terms. A stemmed term can't contain " & ", so only operators change.
        # shortcut: under OR a -exclusion no longer excludes ('fall' | !'dementia'); fix before keeping OR.
        " (select case when %(any_term)s"
        "   then replace(websearch_to_tsquery('english', %(query)s)::text, ' & ', ' | ')::tsquery"
        "   else websearch_to_tsquery('english', %(query)s) end) as t(q)"
        " where c.owner_id = %(owner)s and to_tsvector('english', c.content) @@ q"
        # A query of only -exclusions matches every other chunk at rank 0; drop those.
        " and ts_rank_cd(to_tsvector('english', c.content), q) > 0"
        " order by score desc, c.id"
        " limit %(n)s",
        {"query": query, "owner": owner_id, "n": n, "any_term": any_term},
    ).fetchall()
    return [RetrievedChunk(*row) for row in rows]
