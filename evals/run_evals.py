"""Score Citewise on the golden set: four Ragas metrics, hit rate at 5, citation validity, refusals.

Run from the repo root (needs requirements-evals.txt):
    python evals/run_evals.py [--mode vector|keyword|hybrid] [--gate] [--grading-sheet PATH]
    python evals/run_evals.py --write-baseline RESULTS RESULTS RESULTS

Asks every golden question, prints one table and writes evals/results/<UTC time>-<mode>.json, which
holds no chunk or answer text. It calls Voyage, the database, Claude and the judge.

--gate exits 1 when a gated score falls too far below evals/baseline.json, and 2 when the two can't
be compared. --write-baseline builds that file from three results files and makes no calls.
Spec: docs/specs/evals.md.
"""

import argparse
import asyncio
import hashlib
import json
import math
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import psycopg

# Running `python evals/run_evals.py` puts evals/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from citewise import config  # noqa: E402
from citewise.pipeline import Result, ask as pipeline_ask  # noqa: E402
from citewise.retrieve import Mode  # noqa: E402
from evals.hit_rate import _labels, is_hit  # noqa: E402
from scripts.ask import _shown  # noqa: E402
from scripts.smoke_test import database_secrets, redact  # noqa: E402

GOLDEN_PATH = Path(__file__).resolve().parent / "golden.json"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
BASELINE_PATH = Path(__file__).resolve().parent / "baseline.json"
COMPARED = (  # runs differing in any of these aren't comparable
    "mode", "judge_model", "judge_effort", "relevancy_strictness", "embedding_model", "ragas_version", "golden_sha256")
UNREACHABLE = "database unreachable — a free Supabase project pauses after a week idle; resume it, then re-run"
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


def _gated_names() -> list[str]:
    return [*config.EVAL_GATED_METRICS, "hit_rate", "citation_validity"]


def gate(summary: dict, baseline: dict) -> list[str]:
    """One message per failed check; an empty list passes."""
    failures = []
    for name in _gated_names():
        now = summary["metrics"].get(name, {"mean": None, "n": 0})
        then, allowed = baseline["metrics"][name], config.EVAL_ALLOWED_DROP[name]
        if now["mean"] is None:
            failures.append(f"{name} was not scored")
            continue
        if then["mean"] - now["mean"] > allowed + 1e-9:  # 0.9 - 0.85 is a hair over 0.05 in floating point
            failures.append(f"{name} fell from {then['mean']:.3f} to {now['mean']:.3f} (allowed drop {allowed})")
        # A judge that stops scoring mustn't pass on what's left. Other n's vary or can't shrink.
        if name in config.EVAL_GATED_METRICS and now["n"] < then["n"]:
            line = f"{name} scored {now['n']} questions; the baseline scored at least {then['n']}"
            if name == "faithfulness" and summary["wrong_refusals"]:  # a refusal has no claims to score
                line += f" (answerable questions refused: {summary['wrong_refusals']})"
            failures.append(line)
    if summary["refusal_rate"]["mean"] != 1:
        failures.append("an unanswerable question was answered")
    return failures


def write_baseline(results: list[dict]) -> dict:
    """Mean and spread per metric over three runs of the same setup."""
    if len(results) != 3 or len({r["created"] for r in results}) != 3:
        raise ValueError("needs the results of three different runs")
    if any(r["partial"] for r in results):
        raise ValueError("a results file is from a partial run")
    for key in COMPARED:
        if len({r[key] for r in results}) != 1:
            raise ValueError(f"the runs differ in {key}")
    metrics = {}
    for name in results[0]["summary"]["metrics"]:
        scored = [r["summary"]["metrics"][name] for r in results]
        runs = [s["mean"] for s in scored]
        if None in runs:
            raise ValueError(f"{name} wasn't scored in every run")
        metrics[name] = {"runs": runs, "mean": sum(runs) / 3, "spread": max(runs) - min(runs),
                         "n": min(s["n"] for s in scored)}
    types = [row["type"] for row in results[0]["rows"]]
    unanswerable = types.count("unanswerable")
    return {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        **{key: results[0][key] for key in COMPARED},
        "n_answerable": len(types) - unanswerable, "n_unanswerable": unanswerable,
        "metrics": metrics,
    }


def _load_baseline(run: dict) -> dict:
    """The committed baseline, checked before any paid call. Raises if this run can't be compared with it."""
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    for key, value in run.items():
        if baseline.get(key) != value:
            raise ValueError(f"{key} differs; re-baseline")
    for name in _gated_names():
        if name not in config.EVAL_ALLOWED_DROP:
            raise ValueError(f"no allowed drop for {name} in config.EVAL_ALLOWED_DROP")
        entry = baseline["metrics"].get(name) or {}
        mean = entry.get("mean")
        # isfinite: every comparison with NaN is False, so a NaN baseline would pass anything.
        if not (isinstance(mean, (int, float)) and math.isfinite(mean) and isinstance(entry.get("n"), int)):
            raise ValueError(f"no usable {name} score")
    return baseline


def _error_line(error: Exception) -> str:
    secrets = [config.VOYAGE_API_KEY, config.ANTHROPIC_API_KEY, *database_secrets(config.DATABASE_URL)]
    return f"({type(error).__name__}): {_shown(redact(str(error), secrets))}"


async def _run(questions, filename, mode, ask, metrics, rows: list, answers: list) -> str | None:
    """Fill rows and answers in question order. Returns the one-line error that stopped the run."""
    for entry in questions:
        try:
            result = ask(entry["question"], config.DEV_OWNER_ID, mode)
        except Exception as error:
            if not rows and isinstance(error, psycopg.OperationalError):
                return UNREACHABLE
            return f"eval failed at {entry['id']} {_error_line(error)}"
        try:
            rows.append(await score_question(entry, result, metrics, filename))
        except Exception as error:  # the judge's exceptions quote its raw reply
            # Type names only. The cause tells a bad request or an outage from an unreadable reply.
            types = ", ".join(type(e).__name__ for e in (error, error.__cause__) if e)
            return (f"judge failed at {entry['id']} ({types}); "
                    "its message can hold the judge's reply, so it isn't shown")
        answers.append((entry, result))
    return None


def _table(summary: dict, answerable: int) -> str:
    lines = [f"{'metric':<20}{'mean':<8}n"]
    for name, value in [*summary["metrics"].items(), ("refusal_rate", summary["refusal_rate"])]:
        mean = "-" if value["mean"] is None else f"{value['mean']:.2f}"
        lines.append(f"{name:<20}{mean:<8}{value['n']}")
    lines.append(f"{'wrong_refusals':<20}{summary['wrong_refusals']:>4}    {answerable}")
    return "\n".join(lines)


def _grading_sheet(mode: str, answers: list) -> str:
    """For hand-grading. Model and PDF text go in indented blocks, so a preview renders none of it."""
    blocks = [f"# Grading sheet ({mode})"]
    for entry, result in answers:
        cited = [
            ("unknown source" if c.filename is None else f"{_shown(c.filename)} p.{_shown(c.page_label)}")
            + ("" if c.verified else " (not verified)")
            for s in result.answer.statements for c in s.citations
        ]
        blocks += [
            f"## {entry['id']}",
            f"Question: {entry['question']}",
            f"Reference: {entry.get('reference', '(unanswerable)')}",
            "Answer:",
            f"    {_shown(result.answer.text)}",
            "Cited pages:",
            "\n".join(f"    {line}" for line in cited or ["none"]),
        ]
    return "\n\n".join(blocks) + "\n"


def _judge_usage(usage: Counter) -> dict:
    spent = {key: usage[key] for key in ("requests", "input_tokens", "output_tokens")}
    spent["cost_usd"] = (spent["input_tokens"] * config.JUDGE_USD_PER_MTOK_INPUT
                         + spent["output_tokens"] * config.JUDGE_USD_PER_MTOK_OUTPUT) / 1_000_000
    return spent


def _save_and_report(run, n_questions, rows, answers, usage, sheet) -> None:
    """Write the results JSON (and the grading sheet), then print. Fewer rows than questions means partial."""
    mode, now = run["mode"], datetime.now(UTC)
    partial = len(rows) < n_questions
    summary = summarize(rows)
    spent = _judge_usage(usage)
    path = RESULTS_DIR / f"{now:%Y%m%dT%H%M%SZ}-{mode}.json"
    path.write_text(json.dumps({
        "created": now.isoformat(timespec="seconds"), **run,
        "partial": partial, "n_questions": n_questions,
        "rows": rows, "summary": summary, "judge_usage": spent,
    }, indent=2) + "\n", encoding="utf-8")
    if sheet and answers:
        sheet.parent.mkdir(parents=True, exist_ok=True)
        # errors="replace": model output can hold a lone surrogate, which UTF-8 can't encode.
        with sheet.open("x", encoding="utf-8", errors="replace") as file:
            file.write(_grading_sheet(mode, answers))
    if not partial:  # means over part of the set would mislead
        answerable = sum(r["type"] != "unanswerable" for r in rows)
        print(f"Mode {mode}: {len(rows)} of {n_questions} questions\n")
        print(_table(summary, answerable) + "\n")
    print(f"Judge: {spent['requests']} requests, {spent['input_tokens']} input + "
          f"{spent['output_tokens']} output tokens, ${spent['cost_usd']:.4f}")
    note = f" (partial, {len(rows)} of {n_questions} questions)" if partial else ""
    print(f"Results{note}: {path}")


def main(argv: list[str] | None = None, *, ask=pipeline_ask, metrics: dict | None = None,
         usage: Counter | None = None) -> None:
    parser = argparse.ArgumentParser(description="Score Citewise on the golden set.")
    parser.add_argument("--mode", choices=get_args(Mode), default=config.DEFAULT_MODE)
    parser.add_argument("--grading-sheet", type=Path, metavar="PATH",
                        help="also write questions and answers for hand-grading, under evals/results/")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--gate", action="store_true", help="compare the run with evals/baseline.json")
    action.add_argument("--write-baseline", nargs="+", type=Path, metavar="RESULTS",
                        help="build evals/baseline.json from three results files")
    args = parser.parse_args(argv)

    if args.write_baseline:
        try:
            baseline = write_baseline([json.loads(p.read_text(encoding="utf-8")) for p in args.write_baseline])
            BASELINE_PATH.write_text(json.dumps(baseline, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        except Exception as error:
            parser.exit(1, f"cannot write the baseline {_error_line(error)}\n")
        print(f"Baseline: {BASELINE_PATH}")
        return

    # Checked before any paid call: resolve() follows ".." and symlinks.
    sheet = args.grading_sheet.resolve() if args.grading_sheet else None
    if sheet and RESULTS_DIR.resolve() not in sheet.parents:
        parser.exit(1, "cannot write the grading sheet: the path must be a file under evals/results/\n")
    if sheet and sheet.exists():  # it may hold the owner's grades
        parser.exit(1, "cannot write the grading sheet: that file already exists\n")

    usage = Counter() if usage is None else usage
    try:
        golden = load_golden(GOLDEN_PATH)
        run = {"mode": args.mode, "judge_model": config.JUDGE_MODEL, "judge_effort": config.JUDGE_EFFORT,
               "relevancy_strictness": config.RELEVANCY_STRICTNESS, "embedding_model": config.EMBEDDING_MODEL,
               "ragas_version": config.RAGAS_VERSION,
               "golden_sha256": hashlib.sha256(GOLDEN_PATH.read_bytes()).hexdigest()}
    except Exception as error:
        parser.exit(1, f"cannot start {_error_line(error)}\n")
    if args.gate:
        try:
            baseline = _load_baseline(run)
        except Exception as error:
            parser.exit(2, f"cannot compare with baseline.json {_error_line(error)}\n")
    try:
        if metrics is None:
            from evals import judge  # here, so the unit tests never need Ragas

            metrics = judge.build_metrics(usage=usage)
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as error:
        parser.exit(1, f"cannot start {_error_line(error)}\n")

    if args.gate:
        metrics = {name: m for name, m in metrics.items() if name in config.EVAL_GATED_METRICS}
    questions, rows, answers = golden["questions"], [], []
    try:
        failure = asyncio.run(
            _run(questions, golden["source"]["filename"], args.mode, ask, metrics, rows, answers))
    finally:  # also on Ctrl-C: these rows are already paid for
        _save_and_report(run, len(questions), rows, answers, usage, sheet)
    if failure:
        parser.exit(1, failure + "\n")
    if args.gate:
        failures = gate(summarize(rows), baseline)
        if failures:
            parser.exit(1, "".join(f"gate failed: {line}\n" for line in failures))
        print("Gate: passed")


if __name__ == "__main__":
    main()
