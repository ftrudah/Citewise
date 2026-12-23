import asyncio
import copy
import json
from types import SimpleNamespace
from uuid import UUID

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
