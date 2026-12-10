import contextlib
import hashlib
import uuid

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from citewise import chunking, config
from citewise.ingest import IngestResult, NoTextError, ingest_pdf

OWNER = uuid.UUID("00000000-0000-0000-0000-000000000001")


def write_pdf(path, texts, roman_pages=0):
    """One page per text ("" = no text). The first `roman_pages` are labelled i, ii, …; the rest 1, 2, …"""
    writer = PdfWriter()
    font = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    }))
    for text in texts:
        page = writer.add_blank_page(width=300, height=100)
        if text:
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            content = DecodedStreamObject()
            content.set_data(f"BT /F1 12 Tf 10 50 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(content)
    if roman_pages:
        writer.set_page_label(0, roman_pages - 1, style="/r")
        writer.set_page_label(roman_pages, len(texts) - 1, style="/D")
    writer.write(path)
    return path


class FakeStore:
    """In-memory stand-in for citewise.db, recording every call."""

    def __init__(self, race=False, on_find=None):
        self.documents = {}  # id -> (owner_id, filename, content_hash, page_count)
        self.chunks = []  # (document_id, owner_id, rows)
        self.calls = []
        self.race = race  # insert_document finds the hash already taken, as when another run wins
        self.on_find = on_find

    def connect(self):
        self.calls.append("connect")
        return contextlib.nullcontext("conn")

    def find_document(self, conn, owner_id, content_hash):
        self.calls.append("find_document")
        if self.on_find:
            self.on_find()
        for doc_id, (owner, _, digest, _) in self.documents.items():
            if (owner, digest) == (owner_id, content_hash):
                return doc_id
        return None

    def insert_document(self, conn, owner_id, filename, content_hash, page_count):
        self.calls.append("insert_document")
        doc_id = uuid.uuid4()
        self.documents[doc_id] = (owner_id, filename, content_hash, page_count)
        return None if self.race else doc_id

    def insert_chunks(self, conn, document_id, owner_id, rows):
        self.calls.append("insert_chunks")
        self.chunks.append((document_id, owner_id, rows))


class FakeEmbed:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, texts):
        self.calls.append(list(texts))
        if self.error:
            raise self.error
        return [[float(i)] * config.EMBEDDING_DIM for i in range(len(texts))]


@pytest.fixture(autouse=True)
def word_tokens(monkeypatch):
    """Count words instead of loading the Voyage tokenizer."""
    monkeypatch.setattr(chunking, "_count_voyage_tokens", lambda text: len(text.split()))


def test_new_pdf_writes_one_document_and_its_chunks(tmp_path):
    pdf = write_pdf(tmp_path / "book.pdf", ["alpha beta", "", "gamma delta"], roman_pages=2)
    store, embed = FakeStore(), FakeEmbed()

    result = ingest_pdf(pdf, OWNER, embed=embed, store=store)

    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert store.documents == {result.document_id: (OWNER, "book.pdf", digest, 3)}
    assert embed.calls == [["alpha beta", "gamma delta"]]
    [(doc_id, owner, rows)] = store.chunks
    assert (doc_id, owner) == (result.document_id, OWNER)
    assert rows == [
        (1, "i", 0, "alpha beta", [0.0] * config.EMBEDDING_DIM, config.EMBEDDING_MODEL),
        (3, "1", 1, "gamma delta", [1.0] * config.EMBEDDING_DIM, config.EMBEDDING_MODEL),
    ]
    assert result == IngestResult(
        document_id=result.document_id,
        already_existed=False,
        page_count=3,
        chunk_count=2,
        empty_pages=[2],
        unreadable={},
    )


def test_rerun_finds_the_document_and_never_embeds(tmp_path):
    pdf = write_pdf(tmp_path / "book.pdf", ["alpha beta"])
    store = FakeStore()
    first = ingest_pdf(pdf, OWNER, embed=FakeEmbed(), store=store)
    embed = FakeEmbed()

    again = ingest_pdf(pdf, OWNER, embed=embed, store=store)

    assert again == IngestResult(document_id=first.document_id, already_existed=True)
    assert embed.calls == []
    assert len(store.documents) == 1 and len(store.chunks) == 1


def test_pdf_with_text_on_no_page_is_refused_before_embedding_or_writing(tmp_path):
    pdf = write_pdf(tmp_path / "scan.pdf", ["", ""])
    store, embed = FakeStore(), FakeEmbed()

    with pytest.raises(NoTextError):
        ingest_pdf(pdf, OWNER, embed=embed, store=store)

    assert embed.calls == []
    assert store.calls == ["connect", "find_document"]  # only the rerun check


def test_embedding_failure_writes_nothing(tmp_path):
    pdf = write_pdf(tmp_path / "book.pdf", ["alpha beta"])
    store = FakeStore()

    with pytest.raises(RuntimeError, match="voyage down"):
        ingest_pdf(pdf, OWNER, embed=FakeEmbed(error=RuntimeError("voyage down")), store=store)

    assert store.calls == ["connect", "find_document"]


def test_losing_the_insert_race_returns_the_winner_and_writes_no_chunks(tmp_path):
    pdf = write_pdf(tmp_path / "book.pdf", ["alpha beta"])
    store = FakeStore(race=True)

    result = ingest_pdf(pdf, OWNER, embed=FakeEmbed(), store=store)

    [winner] = store.documents
    assert result == IngestResult(document_id=winner, already_existed=True)
    assert store.chunks == []


def test_ingests_the_bytes_it_hashed_even_if_the_file_changes_after(tmp_path):
    pdf = write_pdf(tmp_path / "book.pdf", ["original text"])
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    store = FakeStore(on_find=lambda: write_pdf(pdf, ["swapped text"]))

    ingest_pdf(pdf, OWNER, embed=FakeEmbed(), store=store)

    [(_, _, stored_digest, _)] = store.documents.values()
    [(_, _, rows)] = store.chunks
    assert stored_digest == digest
    assert [row[3] for row in rows] == ["original text"]
