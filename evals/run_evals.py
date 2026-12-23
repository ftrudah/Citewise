"""Score Citewise on the golden set: four Ragas metrics, hit rate at 5, citation validity, refusals.

Spec: docs/specs/evals.md. Provides load_golden, score_question and summarize; the command line
arrives in T6 and T7.
"""

import json
import math
import sys
from pathlib import Path

# Running `python evals/run_evals.py` puts evals/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from citewise.pipeline import Result  # noqa: E402
from evals.hit_rate import _labels, is_hit  # noqa: E402

GOLDEN_PATH = Path(__file__).resolve().parent / "golden.json"
TYPES = ("paraphrased", "keyword-heavy", "unanswerable")
METRIC_INPUTS = {  # what each Ragas metric's ascore takes
    "faithfulness": ("user_input", "response", "retrieved_contexts"),
    "answer_relevancy": ("user_input", "response"),
    "context_precision": ("user_input", "reference", "retrieved_contexts"),
    "context_recall": ("user_input", "reference", "retrieved_contexts"),
}


def _is_clean_text(value) -> bool:
    return isinstance(value, str) and value != "" and value == value.strip()


def load_golden(path: Path = GOLDEN_PATH) -> dict:
    """Read the golden set and check its shape; a bad entry raises ValueError naming it."""
    golden = json.loads(path.read_text(encoding="utf-8"))
    if not _is_clean_text(golden.get("source", {}).get("filename")):
        raise ValueError("source.filename must be a non-empty string with no stray spaces")
    if not golden.get("questions"):
        raise ValueError("no questions")
    seen = set()
    for number, q in enumerate(golden["questions"], start=1):
        qid = q.get("id")
        if not _is_clean_text(qid):
            raise ValueError(f"question {number}: id must be a non-empty string with no stray spaces")
        if qid in seen:
            raise ValueError(f"duplicate id {qid}")
        seen.add(qid)
        if q.get("type") not in TYPES:
            raise ValueError(f"{qid} has unknown type {q.get('type')!r}")
        unanswerable = q["type"] == "unanswerable"
        if q.get("answerable", True) is not (not unanswerable):  # `is`: the string "false" counts as true elsewhere
            rule = "false when type is unanswerable" if unanswerable else "true unless type is unanswerable"
            raise ValueError(f"{qid}: answerable must be {rule}")
        for field in ("question",) if unanswerable else ("question", "page_label", "quote", "reference"):
            if not _is_clean_text(q.get(field)):
                raise ValueError(f"{qid}: {field} must be a non-empty string with no stray spaces")
    return golden


async def score_question(entry: dict, result: Result, metrics: dict, filename: str) -> dict:
    """One results row: ids, scores, flags and counts, never chunk or answer text. A None score means not scored."""
    unanswerable = entry["type"] == "unanswerable"
    refused = not result.answer.answerable
    citations = [c for s in result.answer.statements for c in s.citations]
    scores = {}
    if not unanswerable:
        inputs = {
            "user_input": entry["question"],
            "response": result.answer.text,
            "reference": entry["reference"],
            "retrieved_contexts": [c.content for c in result.contexts],
        }
        for name, metric in metrics.items():
            wanted = METRIC_INPUTS[name]
            if "retrieved_contexts" in wanted and not result.contexts:
                scores[name] = 0.0  # Ragas raises on empty contexts
            elif refused and name == "answer_relevancy":
                scores[name] = 0.0  # what Ragas gives a noncommittal answer
            elif refused and name == "faithfulness":
                scores[name] = None  # a refusal makes no claims
            else:
                value = float((await metric.ascore(**{key: inputs[key] for key in wanted})).value)
                scores[name] = None if math.isnan(value) else value
    return {
        "id": entry["id"],
        "type": entry["type"],
        "refused": refused,
        "hit": None if unanswerable else is_hit(result.contexts, entry, filename),
        "page_labels": [_labels([c], filename) for c in result.contexts],
        "citations": len(citations),
        "citations_verified": sum(c.verified for c in citations),
        "scores": scores,
    }


def _mean(values) -> dict:
    """Mean and count of the values that were scored."""
    scored = [v for v in values if v is not None]
    return {"mean": sum(scored) / len(scored) if scored else None, "n": len(scored)}


def summarize(rows: list[dict]) -> dict:
    """Every metric over the answerable questions, and the refusal rate over the unanswerable ones."""
    answerable = [r for r in rows if r["type"] != "unanswerable"]
    names = dict.fromkeys(name for r in answerable for name in r["scores"])
    metrics = {name: _mean(r["scores"].get(name) for r in answerable) for name in names}
    metrics["hit_rate"] = _mean(r["hit"] for r in answerable)
    citations = sum(r["citations"] for r in answerable)
    verified = sum(r["citations_verified"] for r in answerable)
    # Pooled over all citations, so an answer with one citation doesn't weigh as much as one with six.
    metrics["citation_validity"] = {"mean": verified / citations if citations else None, "n": citations}
    return {
        "metrics": metrics,
        "refusal_rate": _mean(r["refused"] for r in rows if r["type"] == "unanswerable"),
        "wrong_refusals": sum(r["refused"] for r in answerable),
    }
