"""Store one PDF: hash it, extract and chunk it, embed the chunks, then write it all in one
transaction. The order lives here; SQL lives in db.py and Voyage calls in embeddings.py."""

import hashlib
import io
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from citewise import config, db
from citewise.chunking import chunk_pages
from citewise.embeddings import embed_documents
from citewise.extract import empty_pages, extract_pages


@dataclass(frozen=True)
class IngestResult:
    document_id: UUID
    already_existed: bool
    page_count: int = 0  # 0 when already_existed: nothing was extracted
    chunk_count: int = 0
    empty_pages: list[int] = field(default_factory=list)
    unreadable: dict[int, int] = field(default_factory=dict)  # page number -> count


class NoTextError(Exception):
    """The PDF has no extractable text on any page (probably scanned)."""


def ingest_pdf(path: str | Path, owner_id: UUID, *, embed=embed_documents, store=db) -> IngestResult:
    path = Path(path)
    pdf_bytes = path.read_bytes()
    content_hash = hashlib.sha256(pdf_bytes).hexdigest()
    with store.connect() as conn:
        existing = store.find_document(conn, owner_id, content_hash)
    if existing is not None:
        return IngestResult(existing, already_existed=True)

    # Parse the bytes that were hashed, so the stored hash always matches the stored text.
    pages = extract_pages(io.BytesIO(pdf_bytes))
    chunks = chunk_pages(pages)
    if not chunks:
        raise NoTextError(f"{path.name} has no extractable text on any page")
    vectors = embed([chunk.content for chunk in chunks])
    rows = [
        (chunk.page, pages[chunk.page - 1].label, chunk.chunk_index, chunk.content, vector,
         config.EMBEDDING_MODEL)
        for chunk, vector in zip(chunks, vectors, strict=True)
    ]

    with store.connect() as conn:
        document_id = store.insert_document(conn, owner_id, path.name, content_hash, len(pages))  # never the directory
        if document_id is None:  # another run stored the same file after our check; nothing was written
            return IngestResult(store.find_document(conn, owner_id, content_hash), already_existed=True)
        store.insert_chunks(conn, document_id, owner_id, rows)
    return IngestResult(
        document_id,
        already_existed=False,
        page_count=len(pages),
        chunk_count=len(chunks),
        empty_pages=empty_pages(pages),
        unreadable={page.number: page.unreadable for page in pages if page.unreadable},
    )
