"""Score Citewise on the golden set: four Ragas metrics, hit rate at 5, citation validity, refusals.

Spec: docs/specs/evals.md. Run from the repo root:
    python evals/run_evals.py [--mode hybrid|vector|keyword] [--gate]
"""

import json
import sys
from pathlib import Path

# Running `python evals/run_evals.py` puts evals/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

GOLDEN_PATH = Path(__file__).resolve().parent / "golden.json"
TYPES = ("paraphrased", "keyword-heavy", "unanswerable")


def load_golden(path: Path = GOLDEN_PATH) -> dict:
    """Read the golden set and check its shape; a bad entry raises ValueError naming it."""
    golden = json.loads(path.read_text(encoding="utf-8"))
    if not golden.get("source", {}).get("filename"):
        raise ValueError("no source.filename")
    seen = set()
    for q in golden["questions"]:
        qid = q.get("id")
        if qid in seen:
            raise ValueError(f"duplicate id {qid}")
        seen.add(qid)
        if q.get("type") not in TYPES:
            raise ValueError(f"{qid} has unknown type {q.get('type')!r}")
        unanswerable = q["type"] == "unanswerable"
        if q.get("answerable", True) == unanswerable:
            rule = "false when type is unanswerable" if unanswerable else "true unless type is unanswerable"
            raise ValueError(f"{qid}: answerable must be {rule}")
        required = ("question",) if unanswerable else ("question", "page_label", "quote", "reference")
        for field in required:
            if not str(q.get(field) or "").strip():
                raise ValueError(f"{qid} is missing {field}")
        if not unanswerable and not isinstance(q["page_label"], str):  # a JSON number never equals the stored label
            raise ValueError(f"{qid}: page_label must be a string")
    return golden
