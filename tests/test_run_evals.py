import copy
import json

import pytest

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
    assert len(golden["questions"]) >= 20
    assert len(golden["questions"]) - len(answerable) >= 3


def test_a_well_formed_file_loads(tmp_path):
    assert run_evals.load_golden(write(tmp_path, GOOD)) == GOOD


@pytest.mark.parametrize("change, message", [
    (lambda qs: qs[1].update(id="q01"), "duplicate id q01"),
    (lambda qs: qs[0].update(type="vague"), "q01 has unknown type 'vague'"),
    (lambda qs: qs[0].pop("type"), "q01 has unknown type None"),
    (lambda qs: qs[0].update(answerable=False), "q01: answerable must be true unless type is unanswerable"),
    (lambda qs: qs[2].pop("answerable"), "u01: answerable must be false when type is unanswerable"),
    (lambda qs: qs[0].pop("reference"), "q01 is missing reference"),
    (lambda qs: qs[0].update(quote="  "), "q01 is missing quote"),
    (lambda qs: qs[1].update(page_label=""), "q02 is missing page_label"),
    (lambda qs: qs[2].update(question=""), "u01 is missing question"),
    (lambda qs: qs[0].update(page_label=13), "q01: page_label must be a string"),
])
def test_a_broken_entry_is_rejected_by_name(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        run_evals.load_golden(write(tmp_path, broken(change)))


def test_a_missing_source_filename_is_rejected(tmp_path):
    golden = {**GOOD, "source": {}}

    with pytest.raises(ValueError, match="no source.filename"):
        run_evals.load_golden(write(tmp_path, golden))
