import asyncio
import copy
import hashlib
import json
import subprocess
from collections import Counter
from types import SimpleNamespace
from uuid import UUID

import psycopg
import pytest

from citewise import config
from citewise.answer import Answer, Citation, Statement
from citewise.extract import extract_pages
from citewise.pipeline import Result
from citewise.retrieve import RetrievedChunk
from evals import run_evals

GOOD = {
    "source": {"filename": "golden.pdf"},
    "questions": [
        {"id": "q01", "type": "paraphrased", "question": "What comes first?", "page_label": "13",
         "quote": "Check the patient's history first", "reference": "The history comes first."},
        {"id": "q02", "type": "keyword-heavy", "question": "What is TUG?", "page_label": "14",
         "quote": "Timed Up and Go test", "reference": "The Timed Up and Go test."},
        {"id": "u01", "type": "unanswerable", "question": "What does it cost?", "answerable": False},
    ],
}


def write(tmp_path, golden):
    path = tmp_path / "golden.json"
    path.write_text(json.dumps(golden), encoding="utf-8")
    return path


def broken(change):
    golden = copy.deepcopy(GOOD)
    change(golden["questions"])
    return golden


def test_committed_golden_set_passes_the_shape_check():
    golden = run_evals.load_golden()

    answerable = [q for q in golden["questions"] if q.get("answerable", True)]
    assert len(answerable) >= 20
    assert len(golden["questions"]) - len(answerable) >= 4


def test_each_committed_quote_is_on_its_own_page_and_no_other():
    golden = run_evals.load_golden()
    pdf = config.DATA_DIR / golden["source"]["filename"]
    if not pdf.exists():
        pytest.skip(f"needs data/{pdf.name}; download link in evals/golden.json")
    pages = {page.label: " ".join(page.text.split()) for page in extract_pages(pdf)}

    found = {q["id"]: [label for label, text in pages.items() if " ".join(q["quote"].split()) in text]
             for q in golden["questions"] if q["type"] != "unanswerable"}

    assert found == {q["id"]: [q["page_label"]] for q in golden["questions"] if q["type"] != "unanswerable"}


def test_a_well_formed_file_loads(tmp_path):
    assert run_evals.load_golden(write(tmp_path, GOOD)) == GOOD


@pytest.mark.parametrize("change, message", [
    (lambda qs: qs[1].update(id="q01"), "duplicate id q01"),
    (lambda qs: qs[0].update(type="vague"), "q01 has unknown type 'vague'"),
    (lambda qs: qs[0].pop("type"), "q01 has unknown type None"),
    (lambda qs: qs[0].update(answerable=False), "q01: answerable must be true unless type is unanswerable"),
    (lambda qs: qs[2].pop("answerable"), "u01: answerable must be false when type is unanswerable"),
    (lambda qs: qs[0].pop("reference"), "q01: reference must be"),
    (lambda qs: qs[0].update(quote="  "), "q01: quote must be"),
    (lambda qs: qs[0].update(quote=12), "q01: quote must be"),
    (lambda qs: qs[1].update(page_label=""), "q02: page_label must be"),
    (lambda qs: qs[2].update(question=""), "u01: question must be"),
    (lambda qs: qs[2].update(answerable="false"), "u01: answerable must be false"),
    (lambda qs: qs[0].update(answerable="no"), "q01: answerable must be true"),
    (lambda qs: qs[0].pop("id"), "question 1: id must be"),
    (lambda qs: qs[0].update(page_label=" 13"), "q01: page_label must be"),
    (lambda qs: qs.clear(), "no questions"),
    (lambda qs: qs[0].update(page_label=13), "q01: page_label must be"),
])
def test_a_broken_entry_is_rejected_by_name(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        run_evals.load_golden(write(tmp_path, broken(change)))


@pytest.mark.parametrize("source", [{}, {"filename": "golden.pdf "}, {"filename": 12}])
def test_a_bad_source_filename_is_rejected(tmp_path, source):
    golden = {**GOOD, "source": source}

    with pytest.raises(ValueError, match="source.filename must be"):
        run_evals.load_golden(write(tmp_path, golden))


DOC = UUID(int=1)
ANSWERABLE, UNANSWERABLE = GOOD["questions"][0], GOOD["questions"][2]
HIT = RetrievedChunk(1, DOC, "golden.pdf", 13, "13", "Check the patient's\nhistory first.", 0.5)
OTHER = RetrievedChunk(2, DOC, "golden.pdf", 14, "14", "Unrelated text.", 0.4)
REFUSAL = Answer(False, [], None)


class FakeMetric:
    def __init__(self, value):
        self.value, self.calls = value, []

    async def ascore(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(value=self.value)


def fake_metrics(**values):
    defaults = {"faithfulness": 0.9, "answer_relevancy": 0.8, "context_precision": 0.7, "context_recall": 0.6}
    return {name: FakeMetric(value) for name, value in {**defaults, **values}.items()}


def answered(*verified):
    """Two statements; one citation per flag, all on the first."""
    citations = [Citation("S1", 1, DOC, "golden.pdf", 13, "13", "a quote", ok, None, False) for ok in verified]
    return Answer(True, [Statement("History first.", citations), Statement("Then greet.", [])], None)


def score(entry, answer, contexts, metrics):
    return asyncio.run(run_evals.score_question(entry, Result(answer, contexts), metrics, "golden.pdf"))


def test_an_answered_question_gets_every_metric_with_the_right_inputs():
    metrics = fake_metrics()

    row = score(ANSWERABLE, answered(True, False), [HIT, OTHER], metrics)

    question = {"user_input": "What comes first?"}
    response = {"response": "History first. Then greet."}
    reference = {"reference": "The history comes first."}
    contexts = {"retrieved_contexts": [HIT.content, OTHER.content]}
    assert metrics["faithfulness"].calls == [question | response | contexts]
    assert metrics["answer_relevancy"].calls == [question | response]
    assert metrics["context_precision"].calls == [question | reference | contexts]
    assert metrics["context_recall"].calls == [question | reference | contexts]
    assert row == {
        "id": "q01", "type": "paraphrased", "refused": False, "hit": True, "page_labels": ["13", "14"],
        "citations": 2, "citations_verified": 1,
        "scores": {"faithfulness": 0.9, "answer_relevancy": 0.8, "context_precision": 0.7, "context_recall": 0.6},
    }


def test_a_wrongly_refused_question_scores_retrieval_only():
    metrics = fake_metrics()

    row = score(ANSWERABLE, REFUSAL, [OTHER], metrics)

    assert metrics["faithfulness"].calls == metrics["answer_relevancy"].calls == []
    assert row["scores"] == {
        "faithfulness": None, "answer_relevancy": 0.0, "context_precision": 0.7, "context_recall": 0.6}
    assert (row["refused"], row["hit"]) == (True, False)


def test_a_page_from_another_document_is_labelled_with_its_filename():
    other_doc = RetrievedChunk(3, UUID(int=2), "handbook.pdf", 13, "13", "Unrelated text.", 0.3)

    row = score(ANSWERABLE, answered(True), [other_doc, HIT], fake_metrics())

    assert (row["page_labels"], row["hit"]) == (["handbook.pdf:13", "13"], True)


def test_zero_contexts_scores_zero_without_a_judge_call():
    metrics = fake_metrics()

    row = score(ANSWERABLE, REFUSAL, [], metrics)

    assert all(m.calls == [] for m in metrics.values())
    assert set(row["scores"].values()) == {0.0}
    assert row["page_labels"] == []


@pytest.mark.parametrize("answer, refused", [(REFUSAL, True), (answered(True), False)])
def test_an_unanswerable_question_records_only_the_refusal(answer, refused):
    metrics = fake_metrics()

    row = score(UNANSWERABLE, answer, [HIT], metrics)

    assert all(m.calls == [] for m in metrics.values())
    assert (row["refused"], row["hit"], row["scores"]) == (refused, None, {})


def test_nan_from_the_judge_is_recorded_as_not_scored():
    row = score(ANSWERABLE, answered(True), [HIT], fake_metrics(faithfulness=float("nan")))

    assert row["scores"]["faithfulness"] is None


def test_only_the_metrics_passed_in_are_scored():
    metrics = {"context_recall": FakeMetric(0.6)}

    assert score(ANSWERABLE, answered(True), [HIT], metrics)["scores"] == {"context_recall": 0.6}


def row(id, type="paraphrased", refused=False, hit=True, citations=0, verified=0, **scores):
    return {"id": id, "type": type, "refused": refused, "hit": hit, "page_labels": [],
            "citations": citations, "citations_verified": verified, "scores": scores}


def test_summarize_leaves_unscored_out_of_means_and_reports_n():
    rows = [
        row("q01", citations=3, verified=3, faithfulness=1.0, answer_relevancy=0.8),
        row("q02", citations=1, verified=0, faithfulness=0.5, answer_relevancy=0.6),
        row("q03", refused=True, hit=False, faithfulness=None, answer_relevancy=0.0),
        row("u01", type="unanswerable", refused=True, hit=None),
        row("u02", type="unanswerable", refused=False, hit=None, citations=6, verified=6),
    ]

    assert run_evals.summarize(rows) == {
        "metrics": {
            "faithfulness": {"mean": 0.75, "n": 2},
            "answer_relevancy": {"mean": pytest.approx(1.4 / 3), "n": 3},
            "hit_rate": {"mean": pytest.approx(2 / 3), "n": 3},
            "citation_validity": {"mean": 0.75, "n": 4},  # pooled 3 of 4, not the 0.5 average of 3/3 and 0/1
        },
        "refusal_rate": {"mean": 0.5, "n": 2},
        "wrong_refusals": 1,
    }


def test_summarize_gives_none_when_nothing_was_scored():
    summary = run_evals.summarize([row("q01", refused=True, hit=False, faithfulness=None)])

    assert summary["metrics"]["faithfulness"] == {"mean": None, "n": 0}
    assert summary["metrics"]["citation_validity"] == {"mean": None, "n": 0}
    assert summary["refusal_rate"] == {"mean": None, "n": 0}


# --- the command line (T6) ---

ENDINGS = {"q01": (answered(True, False), [HIT]), "q02": (answered(True, True), [OTHER]), "u01": (REFUSAL, [OTHER])}
UNREACHABLE = "database unreachable — a free Supabase project pauses after a week idle; resume it, then re-run\n"


@pytest.fixture
def results_dir(tmp_path, monkeypatch):
    directory = tmp_path / "evals" / "results"
    monkeypatch.setattr(run_evals, "GOLDEN_PATH", write(tmp_path, GOOD))
    monkeypatch.setattr(run_evals, "RESULTS_DIR", directory)
    monkeypatch.setattr(run_evals, "BASELINE_PATH", tmp_path / "evals" / "baseline.json")
    return directory


def fake_ask(endings=None, calls=None):
    """Answers by question id. An exception instance in place of an ending is raised."""
    endings = {**ENDINGS, **(endings or {})}

    def ask(question, owner_id, mode):
        qid = next(q["id"] for q in GOOD["questions"] if q["question"] == question)
        if calls is not None:
            calls.append((qid, owner_id, mode))
        if isinstance(endings[qid], BaseException):
            raise endings[qid]
        return Result(*endings[qid])

    return ask


def saved(directory):
    [path] = directory.glob("*.json")
    return path, json.loads(path.read_text(encoding="utf-8"))


def failed_run(capsys, argv=(), code=1, **kwargs):
    with pytest.raises(SystemExit) as exit:
        run_evals.main(list(argv), **{"ask": fake_ask(), "metrics": fake_metrics(), **kwargs})
    assert exit.value.code == code
    return capsys.readouterr()


def test_a_run_prints_one_table_and_saves_one_results_file(results_dir, capsys):
    calls = []
    usage = Counter(requests=8, input_tokens=13988, output_tokens=744)

    run_evals.main([], ask=fake_ask(calls=calls), metrics=fake_metrics(), usage=usage)

    assert calls == [(qid, config.DEV_OWNER_ID, "hybrid") for qid in ("q01", "q02", "u01")]
    path, saved_run = saved(results_dir)
    assert path.name.endswith("Z-hybrid.json")
    assert capsys.readouterr().out == (
        "Mode hybrid: 3 of 3 questions\n"
        "\n"
        "metric              mean    n\n"
        "faithfulness        0.90    2\n"
        "answer_relevancy    0.80    2\n"
        "context_precision   0.70    2\n"
        "context_recall      0.60    2\n"
        "hit_rate            0.50    2\n"
        "citation_validity   0.75    4\n"
        "refusal_rate        1.00    1\n"
        "wrong_refusals         0    2\n"
        "\n"
        "Judge: 8 requests, 13988 input + 744 output tokens, $0.0354\n"
        f"Results: {path}\n"
    )
    assert set(saved_run) == {"created", "mode", "judge_model", "ragas_version", "golden_sha256",
                              "judge_effort", "relevancy_strictness", "embedding_model",
                              "partial", "n_questions", "rows", "summary", "judge_usage"}
    assert (saved_run["mode"], saved_run["partial"], saved_run["n_questions"]) == ("hybrid", False, 3)
    assert (saved_run["judge_model"], saved_run["ragas_version"]) == (config.JUDGE_MODEL, config.RAGAS_VERSION)
    assert saved_run["golden_sha256"] == hashlib.sha256(run_evals.GOLDEN_PATH.read_bytes()).hexdigest()
    assert [r["id"] for r in saved_run["rows"]] == ["q01", "q02", "u01"]
    assert saved_run["summary"] == run_evals.summarize(saved_run["rows"])
    assert saved_run["judge_usage"] == {"requests": 8, "input_tokens": 13988, "output_tokens": 744,
                                        "cost_usd": pytest.approx(0.035416)}


def test_the_mode_flag_reaches_ask_and_the_filename(results_dir):
    calls = []

    run_evals.main(["--mode", "keyword"], ask=fake_ask(calls=calls), metrics=fake_metrics())

    assert {mode for _, _, mode in calls} == {"keyword"}
    path, saved_run = saved(results_dir)
    assert path.name.endswith("Z-keyword.json") and saved_run["mode"] == "keyword"


def test_no_chunk_answer_or_quote_text_is_saved_or_printed(results_dir, capsys):
    chunk = RetrievedChunk(1, DOC, "golden.pdf", 13, "13", "SECRET-CHUNK", 0.5)
    citation = Citation("S1", 1, DOC, "golden.pdf", 13, "13", "SECRET-QUOTE", True, None, False)
    answer = Answer(True, [Statement("SECRET-ANSWER", [citation])], None)

    run_evals.main([], ask=fake_ask({"q01": (answer, [chunk])}), metrics=fake_metrics())

    everything = saved(results_dir)[0].read_text(encoding="utf-8") + capsys.readouterr().out
    assert "SECRET" not in everything
    assert not list(results_dir.glob("*.md"))  # no grading sheet unless asked


def test_the_whole_run_uses_one_event_loop(results_dir):
    loops = []

    class LoopMetric(FakeMetric):
        async def ascore(self, **kwargs):
            loops.append(asyncio.get_running_loop())
            return await super().ascore(**kwargs)

    run_evals.main([], ask=fake_ask(), metrics={"context_recall": LoopMetric(1.0)})

    assert len(loops) == 2 and loops[0] is loops[1]


def test_an_unreachable_database_at_the_first_ask_says_so(results_dir, capsys):
    error = psycopg.OperationalError("connection to server failed: timeout")

    output = failed_run(capsys, ask=fake_ask({"q01": error}))

    assert output.err == UNREACHABLE
    path, saved_run = saved(results_dir)
    assert (saved_run["partial"], saved_run["rows"]) == (True, [])
    assert output.out == (
        "Judge: 0 requests, 0 input + 0 output tokens, $0.0000\n"
        f"Results (partial, 0 of 3 questions): {path}\n"
    )


def test_a_run_with_no_answers_leaves_no_grading_sheet(results_dir, capsys):
    sheet = results_dir / "grading.md"

    failed_run(capsys, ["--grading-sheet", str(sheet)], ask=fake_ask({"q01": RuntimeError("down")}))

    assert not sheet.exists()


def test_a_later_error_keeps_finished_rows_and_redacts_secrets(results_dir, capsys, monkeypatch):
    monkeypatch.setattr(config, "VOYAGE_API_KEY", "pa-PLANTED-KEY")
    error = psycopg.OperationalError("lost\nconnection \x1b[31m pa-PLANTED-KEY")

    output = failed_run(capsys, ask=fake_ask({"q02": error}))

    assert output.err == "eval failed at q02 (OperationalError): lost connection <U+001B>[31m ***\n"
    saved_run = saved(results_dir)[1]
    assert saved_run["partial"] is True
    assert [r["id"] for r in saved_run["rows"]] == ["q01"]


def test_a_judge_error_never_shows_its_message(results_dir, capsys):
    class BrokenMetric(FakeMetric):
        async def ascore(self, **kwargs):
            raise RuntimeError("SECRET raw judge reply")

    output = failed_run(capsys, metrics={"context_recall": BrokenMetric(0)})

    assert output.err == "judge failed at q01 (RuntimeError); its message can hold the judge's reply, so it isn't shown\n"
    assert "SECRET" not in output.out + saved(results_dir)[0].read_text(encoding="utf-8")


def test_an_interrupted_run_still_saves_the_finished_rows(results_dir):
    with pytest.raises(KeyboardInterrupt):
        run_evals.main([], ask=fake_ask({"q02": KeyboardInterrupt()}), metrics=fake_metrics())

    saved_run = saved(results_dir)[1]
    assert saved_run["partial"] is True and [r["id"] for r in saved_run["rows"]] == ["q01"]


def test_a_broken_golden_set_stops_before_any_call(results_dir, capsys, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(run_evals, "GOLDEN_PATH", write(tmp_path, {**GOOD, "questions": []}))

    output = failed_run(capsys, ask=fake_ask(calls=calls))

    assert output.err == "cannot start (ValueError): no questions\n"
    assert calls == [] and not results_dir.exists()


def test_the_grading_sheet_holds_escaped_answers_and_cited_pages(results_dir):
    cited = Citation("S1", 1, DOC, "golden.pdf", 13, "13", "a quote", True, None, False)
    unknown = Citation("S9", None, None, None, None, None, "a quote", False, "unknown source", False)
    answer = Answer(True, [Statement("History\x1b[31m first.\n![x](http://evil)", [cited, unknown])], None)
    sheet = results_dir / "grading.md"

    run_evals.main(["--grading-sheet", str(sheet)], ask=fake_ask({"q01": (answer, [HIT])}), metrics=fake_metrics())

    text = sheet.read_text(encoding="utf-8")
    assert text.startswith(
        "# Grading sheet (hybrid)\n"
        "\n"
        "## q01\n"
        "\n"
        "Question: What comes first?\n"
        "\n"
        "Reference: The history comes first.\n"
        "\n"
        "Answer:\n"
        "\n"
        "    History<U+001B>[31m first. ![x](http://evil)\n"
        "\n"
        "Cited pages:\n"
        "\n"
        "    golden.pdf p.13\n"
        "    unknown source (not verified)\n"
        "\n"
        "## q02\n"
    )
    assert text.endswith(
        "## u01\n"
        "\n"
        "Question: What does it cost?\n"
        "\n"
        "Reference: (unanswerable)\n"
        "\n"
        "Answer:\n"
        "\n"
        "    The document doesn't contain an answer to this question.\n"
        "\n"
        "Cited pages:\n"
        "\n"
        "    none\n"
    )


@pytest.mark.parametrize("target", ["grading.md", "evals/results/../grading.md", "evals/results",
                                    "evals/results/link/grading.md"])
def test_a_grading_sheet_outside_the_results_folder_is_refused(results_dir, capsys, tmp_path, target):
    calls = []
    results_dir.mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    (results_dir / "link").symlink_to(tmp_path / "elsewhere")

    output = failed_run(capsys, ["--grading-sheet", str(tmp_path / target)], ask=fake_ask(calls=calls))

    assert output.err == "cannot write the grading sheet: the path must be a file under evals/results/\n"
    assert calls == []


def test_an_existing_grading_sheet_is_never_overwritten(results_dir, capsys):
    calls = []
    results_dir.mkdir(parents=True)
    sheet = results_dir / "grading.md"
    sheet.write_text("my grades", encoding="utf-8")

    output = failed_run(capsys, ["--grading-sheet", str(sheet)], ask=fake_ask(calls=calls))

    assert output.err == "cannot write the grading sheet: that file already exists\n"
    assert calls == [] and sheet.read_text(encoding="utf-8") == "my grades"


def test_a_lone_surrogate_from_the_model_does_not_lose_the_grading_sheet(results_dir):
    answer = Answer(True, [Statement("Bad \ud800 character.", [])], None)
    sheet = results_dir / "grading.md"

    run_evals.main(["--grading-sheet", str(sheet)], ask=fake_ask({"q01": (answer, [HIT])}), metrics=fake_metrics())

    assert "Bad ? character." in sheet.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["20260101T000000Z-hybrid.json", "grading.md"])
def test_results_are_git_ignored(name):
    command = ["git", "check-ignore", "--quiet", f"evals/results/{name}"]

    assert subprocess.run(command, cwd=config.PROJECT_ROOT).returncode == 0


# --- the gate and the baseline (T7) ---

RAGAS = config.EVAL_GATED_METRICS
GATED = (*RAGAS, "hit_rate", "citation_validity")


@pytest.fixture
def drops(monkeypatch):
    values = dict.fromkeys(GATED, 0.05)
    monkeypatch.setattr(config, "EVAL_ALLOWED_DROP", values)
    return values


def summary(refusal=1.0, **changes):
    metrics = {name: {"mean": 0.9, "n": 20} for name in GATED}
    metrics.update(changes)
    return {"metrics": metrics, "refusal_rate": {"mean": refusal, "n": 4}, "wrong_refusals": 0}


BASE = {"metrics": {name: {"mean": 0.9, "n": 20} for name in GATED}}


@pytest.mark.parametrize("name", GATED)
def test_the_gate_passes_at_exactly_the_allowed_drop_and_fails_just_past_it(drops, name):
    # 0.9 - 0.85 is 0.05000000000000004 in floating point: still "exactly the allowed drop".
    assert run_evals.gate(summary(**{name: {"mean": 0.85, "n": 20}}), BASE) == []
    assert run_evals.gate(summary(**{name: {"mean": 0.849, "n": 20}}), BASE) == [
        f"{name} fell from 0.900 to 0.849 (allowed drop 0.05)"]


def test_an_answered_unanswerable_question_fails_the_gate(drops):
    assert run_evals.gate(summary(refusal=0.75), BASE) == ["an unanswerable question was answered"]


@pytest.mark.parametrize("name", RAGAS)
def test_a_gated_metric_that_scored_fewer_questions_fails(drops, name):
    assert run_evals.gate(summary(**{name: {"mean": 1.0, "n": 19}}), BASE) == [
        f"{name} scored 19 questions; the baseline scored at least 20"]


def test_a_lower_faithfulness_count_says_how_many_questions_were_refused(drops):
    # A refused answer has no faithfulness score, so without this the line blames the judge.
    run = {**summary(faithfulness={"mean": 0.9, "n": 19}, context_recall={"mean": 0.9, "n": 19}),
           "wrong_refusals": 1}

    assert run_evals.gate(run, BASE) == [
        "faithfulness scored 19 questions; the baseline scored at least 20 (answerable questions refused: 1)",
        "context_recall scored 19 questions; the baseline scored at least 20"]  # refusals don't lower this one


def test_fewer_citations_than_the_baseline_passes(drops):
    assert run_evals.gate(summary(citation_validity={"mean": 0.9, "n": 3}), BASE) == []


@pytest.mark.parametrize("name", GATED)
def test_a_metric_that_scored_nothing_fails(drops, name):
    assert run_evals.gate(summary(**{name: {"mean": None, "n": 0}}), BASE) == [f"{name} was not scored"]


SETTINGS = ("judge_effort", "relevancy_strictness", "embedding_model")


def settings():
    return {"judge_effort": config.JUDGE_EFFORT, "relevancy_strictness": config.RELEVANCY_STRICTNESS,
            "embedding_model": config.EMBEDDING_MODEL}


def results(created, faithfulness, n=2, **changes):
    metrics = {name: {"mean": 0.5, "n": 2} for name in GATED}
    metrics["faithfulness"] = {"mean": faithfulness, "n": n}
    return {"created": created, "mode": "hybrid", "judge_model": config.JUDGE_MODEL,
            "ragas_version": config.RAGAS_VERSION, "golden_sha256": "abc", **settings(), "partial": False,
            "rows": [row("q01"), row("q02"), row("u01", type="unanswerable")],
            "summary": {"metrics": metrics}, **changes}


THREE = [results("t1", 0.7), results("t2", 0.9, n=1), results("t3", 0.8)]


def test_write_baseline_gives_the_mean_spread_and_lowest_n():
    baseline = run_evals.write_baseline(THREE)

    assert baseline["metrics"]["faithfulness"] == {
        "runs": [0.7, 0.9, 0.8], "mean": pytest.approx(0.8), "spread": pytest.approx(0.2), "n": 1}
    assert set(baseline["metrics"]) == set(GATED)
    assert {key: baseline[key] for key in ("mode", "judge_model", "ragas_version", "golden_sha256")} == {
        "mode": "hybrid", "judge_model": config.JUDGE_MODEL, "ragas_version": config.RAGAS_VERSION,
        "golden_sha256": "abc"}
    assert {key: baseline[key] for key in SETTINGS} == settings()
    assert (baseline["n_answerable"], baseline["n_unanswerable"]) == (2, 1)


@pytest.mark.parametrize("runs, message", [
    (THREE[:2], "three different runs"),
    ([*THREE, results("t4", 0.8)], "three different runs"),
    ([THREE[0], THREE[0], THREE[2]], "three different runs"),
    ([*THREE[:2], results("t3", 0.8, partial=True)], "partial"),
    ([*THREE[:2], results("t3", 0.8, mode="vector")], "differ in mode"),
    ([*THREE[:2], results("t3", 0.8, judge_model="other")], "differ in judge_model"),
    ([*THREE[:2], results("t3", 0.8, ragas_version="0.0")], "differ in ragas_version"),
    ([*THREE[:2], results("t3", 0.8, golden_sha256="def")], "differ in golden_sha256"),
    *(([*THREE[:2], results("t3", 0.8, **{key: "other"})], f"differ in {key}") for key in SETTINGS),
    ([*THREE[:2], results("t3", None)], "faithfulness wasn't scored in every run"),
])
def test_write_baseline_refuses_runs_it_cannot_average(runs, message):
    with pytest.raises(ValueError, match=message):
        run_evals.write_baseline(runs)


def save_results(tmp_path, runs):
    paths = []
    for number, run in enumerate(runs):
        paths.append(tmp_path / f"run{number}.json")
        paths[-1].write_text(json.dumps(run), encoding="utf-8")
    return [str(path) for path in paths]


def test_the_write_baseline_flag_writes_the_file_and_calls_nothing(results_dir, capsys, tmp_path):
    calls = []
    run_evals.BASELINE_PATH.parent.mkdir(parents=True)

    run_evals.main(["--write-baseline", *save_results(tmp_path, THREE)], ask=fake_ask(calls=calls), metrics={})

    written = json.loads(run_evals.BASELINE_PATH.read_text(encoding="utf-8"))
    assert written["metrics"]["faithfulness"]["runs"] == [0.7, 0.9, 0.8]
    assert capsys.readouterr().out == f"Baseline: {run_evals.BASELINE_PATH}\n"
    assert calls == [] and not results_dir.exists()


def test_a_refused_write_leaves_the_old_baseline_alone(results_dir, capsys, tmp_path):
    run_evals.BASELINE_PATH.parent.mkdir(parents=True)
    run_evals.BASELINE_PATH.write_text("old", encoding="utf-8")

    output = failed_run(capsys, ["--write-baseline", *save_results(tmp_path, THREE[:2])])

    assert output.err == "cannot write the baseline (ValueError): needs the results of three different runs\n"
    assert run_evals.BASELINE_PATH.read_text(encoding="utf-8") == "old"


def test_gate_and_write_baseline_cannot_be_combined(results_dir, capsys):
    failed_run(capsys, ["--gate", "--write-baseline", "a.json"], code=2)


def committed_baseline(**changes):
    """A baseline that matches a fake run on GOOD exactly."""
    means = {"faithfulness": (0.9, 2), "answer_relevancy": (0.8, 2), "context_precision": (0.7, 2),
             "context_recall": (0.6, 2), "hit_rate": (0.5, 2), "citation_validity": (0.75, 4)}
    baseline = {"mode": "hybrid", "judge_model": config.JUDGE_MODEL, "ragas_version": config.RAGAS_VERSION, **settings(),
                "golden_sha256": hashlib.sha256(run_evals.GOLDEN_PATH.read_bytes()).hexdigest(),
                "metrics": {name: {"mean": mean, "n": n} for name, (mean, n) in means.items()}, **changes}
    run_evals.BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
    run_evals.BASELINE_PATH.write_text(json.dumps(baseline), encoding="utf-8")


def test_a_matching_run_passes_the_gate(results_dir, drops, capsys):
    committed_baseline()

    run_evals.main(["--gate"], ask=fake_ask(), metrics=fake_metrics())

    assert capsys.readouterr().out.endswith("Gate: passed\n")


def test_a_worse_run_fails_the_gate_with_one_line_per_check(results_dir, drops, capsys):
    committed_baseline()
    endings = {"u01": (answered(True), [OTHER])}

    output = failed_run(capsys, ["--gate"], ask=fake_ask(endings), metrics=fake_metrics(context_recall=0.1))

    assert output.err == ("gate failed: context_recall fell from 0.600 to 0.100 (allowed drop 0.05)\n"
                          "gate failed: an unanswerable question was answered\n")
    assert saved(results_dir)[1]["partial"] is False


def test_the_gate_calls_only_the_gated_metrics(results_dir, drops, monkeypatch):
    monkeypatch.setattr(config, "EVAL_GATED_METRICS", ("faithfulness",))
    committed_baseline()
    metrics = fake_metrics()

    run_evals.main(["--gate"], ask=fake_ask(), metrics=metrics)

    assert [name for name, metric in metrics.items() if metric.calls] == ["faithfulness"]


def test_a_run_that_stops_partway_never_passes_the_gate(results_dir, drops, capsys):
    committed_baseline()

    output = failed_run(capsys, ["--gate"], ask=fake_ask({"q02": RuntimeError("down")}))

    assert output.err == "eval failed at q02 (RuntimeError): down\n"
    assert "Gate" not in output.out


def cannot_compare(capsys, message):
    calls = []
    output = failed_run(capsys, ["--gate"], code=2, ask=fake_ask(calls=calls))
    assert output.err.startswith("cannot compare with baseline.json (") and output.err.count("\n") == 1
    assert message in output.err
    assert calls == []  # found before anything is paid for


@pytest.mark.parametrize("key", ["mode", "judge_model", "ragas_version", "golden_sha256", *SETTINGS])
def test_a_baseline_measured_differently_is_refused(results_dir, drops, capsys, key):
    committed_baseline(**{key: "other"})

    cannot_compare(capsys, f"{key} differs; re-baseline")


def test_a_missing_baseline_is_refused(results_dir, drops, capsys):
    cannot_compare(capsys, "(FileNotFoundError)")


def test_a_missing_threshold_is_refused(results_dir, capsys, monkeypatch):
    monkeypatch.setattr(config, "EVAL_ALLOWED_DROP", {})
    committed_baseline()

    cannot_compare(capsys, "no allowed drop for faithfulness in config.EVAL_ALLOWED_DROP")


@pytest.mark.parametrize("entry", [None, {}, {"mean": None, "n": 2}, {"mean": float("nan"), "n": 2},
                                   {"mean": 0.9}])
def test_a_baseline_without_a_usable_score_is_refused(results_dir, drops, capsys, entry):
    metrics = {name: {"mean": 0.5, "n": 2} for name in GATED}
    committed_baseline(metrics={**metrics, "hit_rate": entry})

    cannot_compare(capsys, "no usable hit_rate score")


def test_three_runs_make_a_baseline_that_the_gate_accepts(results_dir, drops, capsys, tmp_path):
    paths = []
    for number in range(3):
        run_evals.main([], ask=fake_ask(), metrics=fake_metrics())
        path, run = saved(results_dir)
        path.unlink()
        run["created"] = f"t{number}"  # three fake runs inside one second would share a time
        paths.append(tmp_path / f"run{number}.json")
        paths[-1].write_text(json.dumps(run), encoding="utf-8")

    run_evals.main(["--write-baseline", *map(str, paths)], metrics={})
    run_evals.main(["--gate"], ask=fake_ask(), metrics=fake_metrics())

    assert capsys.readouterr().out.endswith("Gate: passed\n")


def test_a_judge_error_names_the_underlying_error_type_only(results_dir, capsys):
    class BrokenMetric(FakeMetric):
        async def ascore(self, **kwargs):
            raise RuntimeError("SECRET raw judge reply") from ConnectionError("SECRET cause")

    output = failed_run(capsys, metrics={"context_recall": BrokenMetric(0)})

    assert output.err == ("judge failed at q01 (RuntimeError, ConnectionError); "
                          "its message can hold the judge's reply, so it isn't shown\n")
