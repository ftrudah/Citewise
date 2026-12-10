"""Store one PDF in Supabase for the dev owner: hash, extract, chunk, embed, insert.

Run from the repo root:
    python scripts/ingest.py data/<file>.pdf

Calls Voyage and writes to the database (DATABASE_URL and VOYAGE_API_KEY in .env). Running it
again on the same file embeds and writes nothing. Errors are one line, exit 1, and never show
a key or the connection string.
"""

import argparse
import sys
from pathlib import Path

import psycopg
from pypdf.errors import DependencyError, PyPdfError
from voyageai.error import VoyageError

# Running `python scripts/ingest.py` puts scripts/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from citewise import config  # noqa: E402
from citewise.ingest import NoTextError, ingest_pdf  # noqa: E402
from scripts.smoke_test import database_secrets, redact  # noqa: E402


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Store one PDF in Supabase for the dev owner.")
    parser.add_argument("pdf", type=Path, help="path to the PDF, e.g. data/<file>.pdf")
    args = parser.parse_args(argv)

    try:
        result = ingest_pdf(args.pdf, config.DEV_OWNER_ID)
    # The file is the problem (same list as show_chunks.py), or it has no text on any page.
    except (OSError, PyPdfError, DependencyError, ValueError, NotImplementedError, NoTextError) as error:
        parser.exit(1, f"cannot ingest {args.pdf}: {error}\n")
    # Setup or a service is the problem: a missing setting, Voyage, or the database.
    except (RuntimeError, VoyageError, psycopg.Error) as error:
        secrets = [config.VOYAGE_API_KEY, *database_secrets(config.DATABASE_URL)]
        message = " ".join(redact(str(error), secrets).split())  # one line, even for multi-line errors
        parser.exit(1, f"ingest failed ({type(error).__name__}): {message}\n")

    print(f"PDF:          {args.pdf}")
    if result.already_existed:
        print(f"Document:     {result.document_id} (already ingested; nothing embedded)")
        return
    unreadable = ", ".join(f"page {page} ({count})" for page, count in result.unreadable.items())
    print(f"Document:     {result.document_id} (new)")
    print(f"Pages:        {result.page_count}")
    print(f"Empty pages:  {result.empty_pages or 'none'}")
    print(f"Unreadable:   {unreadable or 'none'}")
    print(f"Chunks:       {result.chunk_count} embedded with {config.EMBEDDING_MODEL}")


if __name__ == "__main__":
    main()
