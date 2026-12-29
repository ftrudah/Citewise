"""Ask a question about the dev owner's PDFs and print a cited answer.

Run from the repo root:
    python scripts/ask.py "<question>" [--mode vector|keyword|hybrid]

Calls Voyage (except in keyword mode), the database and Claude. Statements, quotes, filenames and
page labels are untrusted (model output and PDF text), so each prints on one line with control
characters escaped. Errors are one line, exit 1, and never show a key or the connection string.
"""

import argparse
import sys
from pathlib import Path
from typing import get_args

import psycopg
from voyageai.error import VoyageError

# Running `python scripts/ask.py` puts scripts/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from citewise import config  # noqa: E402
from citewise.answer import AnswerError, Citation  # noqa: E402
from citewise.pipeline import ask  # noqa: E402
from citewise.retrieve import Mode  # noqa: E402
from scripts.show_chunks import escape_controls  # noqa: E402
from scripts.smoke_test import database_secrets, redact  # noqa: E402

UNREADABLE_NOTE = "This passage has a character the PDF didn't store; it's shown in [brackets]."


def _shown(text: str) -> str:
    """One line, controls escaped: a newline in model text could otherwise fake a [verified] line."""
    return escape_controls(" ".join(text.split()))


def _citation_line(c: Citation) -> str:
    mark = "[verified]" if c.verified else f"[NOT VERIFIED: {c.reason}]"
    where = f"{_shown(c.filename)} p.{_shown(c.page_label)}" if c.filename is not None else "unknown source"
    return f'   {mark} {where}: "{_shown(c.quote)}"'


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Ask a question and print a cited answer.")
    parser.add_argument("question")
    parser.add_argument("--mode", choices=get_args(Mode), default=config.DEFAULT_MODE)
    args = parser.parse_args(argv)

    try:
        result = ask(args.question, config.DEV_OWNER_ID, args.mode)
    except ValueError as error:  # retrieve's own message about the question
        parser.exit(1, f"cannot ask: {error}\n")
    except AnswerError as error:  # fixed text, never model output
        parser.exit(1, f"answer failed: {error}\n")
    # Setup or a service is the problem: a missing setting, Voyage, or the database.
    except (RuntimeError, VoyageError, psycopg.Error) as error:
        secrets = [config.VOYAGE_API_KEY, config.ANTHROPIC_API_KEY, *database_secrets(config.DATABASE_URL)]
        message = " ".join(redact(str(error), secrets).split())
        parser.exit(1, f"ask failed ({type(error).__name__}): {message}\n")

    answer = result.answer
    if not answer.answerable:
        print(answer.text)
        return
    for n, statement in enumerate(answer.statements, start=1):
        print(f"{n}. {_shown(statement.text)}")
        for c in statement.citations:
            print(_citation_line(c))
            if c.unreadable:
                print(f"      Note: {UNREADABLE_NOTE}")
    if answer.warning:
        print(f"\nWarning: {answer.warning}")


if __name__ == "__main__":
    main()
