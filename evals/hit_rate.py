"""Score retrieval with hit rate at k over the answerable questions in evals/golden.json.

Run from the repo root:
    python evals/hit_rate.py [--misses]

Calls Voyage once per question and queries the database as config.DEV_OWNER_ID. --misses lists
each missed question with the page labels it got, never chunk text (chunks are untrusted PDF text).
"""

import argparse
import json
import sys
from pathlib import Path

import psycopg
from voyageai.error import VoyageError

# Running `python evals/hit_rate.py` puts evals/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from citewise import config  # noqa: E402
from citewise.embeddings import embed_query  # noqa: E402
from citewise.retrieve import retrieve  # noqa: E402
from scripts.show_chunks import escape_controls  # noqa: E402
from scripts.smoke_test import database_secrets, redact  # noqa: E402

GOLDEN_PATH = Path(__file__).resolve().parent / "golden.json"
# (row name, retrieve mode, any_term). The -any rows are T8's temporary AND/OR comparison.
ROWS = [
    ("vector", "vector", False),
    ("keyword", "keyword", False),
    ("keyword-any", "keyword", True),
    ("hybrid", "hybrid", False),
    ("hybrid-any", "hybrid", True),
]


def _collapse(text: str) -> str:
    # pypdf ends every printed line with a newline, so quotes are compared with whitespace collapsed.
    return " ".join(text.split())


def is_hit(chunks, entry: dict, filename: str) -> bool:
    """True when a chunk from `filename` on entry["page_label"] contains entry["quote"]."""
    quote = _collapse(entry["quote"])
    if not quote:  # "" is in every string, so an empty quote would hit on any chunk
        raise ValueError(f"golden entry {entry['id']} has an empty quote")
    return any(
        c.filename == filename and c.page_label == entry["page_label"] and quote in _collapse(c.content)
        for c in chunks
    )


def hit_rate(results: dict, golden: dict) -> float:
    """results maps question id -> retrieved chunks. Hits ÷ answerable questions; unanswerable are skipped."""
    filename = golden["source"]["filename"]
    answerable = [q for q in golden["questions"] if q.get("answerable", True)]
    if not answerable:
        raise ValueError("the golden set has no answerable questions")
    return sum(is_hit(results[q["id"]], q, filename) for q in answerable) / len(answerable)


def _cached(embed):
    """One embedding per question, shared by every row, so rows differ only by mode."""
    vectors = {}

    def cached(text):
        if text not in vectors:
            vectors[text] = embed(text)
        return vectors[text]

    return cached


def _labels(chunks, filename: str) -> str:
    # Other documents' pages get a filename prefix; never print chunk text. Labels come from the PDF: escape them.
    labels = (c.page_label if c.filename == filename else f"{c.filename}:{c.page_label}" for c in chunks)
    return ", ".join(escape_controls(label) for label in labels)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Hit rate at k per retrieval mode on the golden set.")
    parser.add_argument("--misses", action="store_true", help="list missed question ids and the page labels retrieved")
    args = parser.parse_args(argv)

    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    filename = golden["source"]["filename"]
    answerable = [q for q in golden["questions"] if q.get("answerable", True)]
    embed = _cached(embed_query)
    try:
        results = {
            name: {q["id"]: retrieve(q["question"], config.DEV_OWNER_ID, mode, any_term=any_term, embed=embed) for q in answerable}
            for name, mode, any_term in ROWS
        }
    # Setup or a service is the problem: a missing setting, Voyage, or the database.
    except (RuntimeError, VoyageError, psycopg.Error) as error:
        secrets = [config.VOYAGE_API_KEY, *database_secrets(config.DATABASE_URL)]
        message = " ".join(redact(str(error), secrets).split())  # one line, even for multi-line errors
        parser.exit(1, f"hit rate failed ({type(error).__name__}): {message}\n")

    misses = {name: [q for q in answerable if not is_hit(results[name][q["id"]], q, filename)] for name in results}
    skipped = len(golden["questions"]) - len(answerable)
    print(f"Golden set:   {filename}, {len(answerable)} answerable ({skipped} unanswerable skipped)")
    print(f"{'mode':<13} hit@{config.TOP_K}   hits")
    for name, missed in misses.items():
        hits = len(answerable) - len(missed)
        print(f"{name:<13} {hits / len(answerable):.2f}    {hits}/{len(answerable)}")

    if args.misses:
        print()
        for name, missed in misses.items():
            if missed:
                got = "; ".join(f"{q['id']} got {_labels(results[name][q['id']], filename) or 'nothing'}" for q in missed)
                print(f"{name}: {got}")


if __name__ == "__main__":
    main()
