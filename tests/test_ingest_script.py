import uuid

import psycopg
import pytest

from citewise import config
from citewise.ingest import IngestResult, NoTextError
from scripts import ingest as script

DOC_ID = uuid.UUID("3f2c0000-0000-0000-0000-000000000001")


def run(monkeypatch, capsys, outcome):
    """Run the script on a fake ingest_pdf that returns `outcome` (or raises it)."""
    def fake_ingest(path, owner_id):
        assert owner_id == config.DEV_OWNER_ID
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(script, "ingest_pdf", fake_ingest)
    try:
        script.main(["data/book.pdf"])
        code = 0
    except SystemExit as exit_:
        code = exit_.code
    out, err = capsys.readouterr()
    return code, out, err


def test_new_document_prints_the_summary(monkeypatch, capsys):
    result = IngestResult(DOC_ID, already_existed=False, page_count=30, chunk_count=28,
                          empty_pages=[2, 29], unreadable={7: 3})

    code, out, _ = run(monkeypatch, capsys, result)

    assert code == 0
    assert out == (
        "PDF:          data/book.pdf\n"
        f"Document:     {DOC_ID} (new)\n"
        "Pages:        30\n"
        "Empty pages:  [2, 29]\n"
        "Unreadable:   page 7 (3)\n"
        f"Chunks:       28 embedded with {config.EMBEDDING_MODEL}\n"
    )


def test_rerun_prints_only_the_document_line(monkeypatch, capsys):
    code, out, _ = run(monkeypatch, capsys, IngestResult(DOC_ID, already_existed=True))

    assert code == 0
    assert out == (
        "PDF:          data/book.pdf\n"
        f"Document:     {DOC_ID} (already ingested; nothing embedded)\n"
    )


def test_pdf_with_no_text_exits_1_with_one_line(monkeypatch, capsys):
    code, out, err = run(monkeypatch, capsys, NoTextError("book.pdf has no extractable text on any page"))

    assert code == 1
    assert out == ""
    assert err.count("\n") == 1 and "no extractable text" in err


def test_database_error_is_printed_with_the_connection_string_masked(monkeypatch, capsys):
    url = "postgresql://postgres.abc:s3cr%40t@db.example.com:5432/postgres"
    monkeypatch.setattr(config, "DATABASE_URL", url)
    error = psycopg.OperationalError(f"connection to {url} failed; password s3cr@t rejected")

    code, _, err = run(monkeypatch, capsys, error)

    assert code == 1
    assert err.count("\n") == 1
    assert "s3cr" not in err and url not in err
