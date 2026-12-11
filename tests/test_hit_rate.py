import json
from pathlib import Path
from uuid import UUID

import pytest

from citewise.retrieve import RetrievedChunk
from evals import hit_rate

DOC = UUID("00000000-0000-0000-0000-0000000000d0")
GOLDEN_FILE = "golden.pdf"


def chunk(chunk_id, page_label, content, filename=GOLDEN_FILE):
    return RetrievedChunk(chunk_id, DOC, filename, int(page_label), page_label, content, 0.5)


ENTRY = {"id": "q01", "question": "What comes first?", "page_label": "13", "quote": "Check the patient's history first"}
FILLER = [chunk(i, "13", f"unrelated text {i}") for i in range(1, 5)]


def test_hit_despite_a_line_break_inside_the_quote():
    text = "Arrive early before the visit.\nCheck the patient's\nhistory first, then  greet them."

    assert hit_rate.is_hit([chunk(1, "13", text)], ENTRY, GOLDEN_FILE)


def test_wrong_page_label_is_a_miss():
    text = "Check the patient's history first."

    assert not hit_rate.is_hit([chunk(1, "12", text)], ENTRY, GOLDEN_FILE)


def test_wrong_filename_is_a_miss():
    text = "Check the patient's history first."

    assert not hit_rate.is_hit([chunk(1, "13", text, filename="other.pdf")], ENTRY, GOLDEN_FILE)


def test_hit_if_any_chunk_matches():
    chunks = FILLER[:3] + [chunk(9, "13", "Check the patient's history first.")] + FILLER[3:]

    assert hit_rate.is_hit(chunks, ENTRY, GOLDEN_FILE)


def test_hit_rate_skips_unanswerable_and_divides_by_answerable():
    golden = {
        "source": {"filename": GOLDEN_FILE},
        "questions": [
            {"id": "q01", "question": "a?", "page_label": "1", "quote": "alpha beta"},
            {"id": "q02", "question": "b?", "page_label": "2", "quote": "gamma delta"},
            {"id": "q03", "question": "c?", "page_label": "3", "quote": "epsilon zeta"},
            {"id": "u01", "question": "d?", "answerable": False},
        ],
    }
    results = {
        "q01": [chunk(1, "1", "alpha\nbeta")],
        "q02": [chunk(2, "2", "nothing here")],
        "q03": FILLER[:2] + [chunk(3, "3", "epsilon zeta")],
    }

    assert hit_rate.hit_rate(results, golden) == pytest.approx(2 / 3)


def test_hit_rate_with_no_answerable_questions_raises():
    golden = {"source": {"filename": GOLDEN_FILE}, "questions": [{"id": "u01", "question": "d?", "answerable": False}]}

    with pytest.raises(ValueError):
        hit_rate.hit_rate({}, golden)


@pytest.mark.parametrize("quote", ["", "  \n "])
def test_empty_quote_raises_instead_of_matching_everything(quote):
    entry = {**ENTRY, "quote": quote}

    with pytest.raises(ValueError, match="q01"):
        hit_rate.is_hit([chunk(1, "13", "any text")], entry, GOLDEN_FILE)


GOLDEN_PATH = Path(__file__).resolve().parent.parent / "evals" / "golden.json"


def golden_problems(golden):
    """What would make hit_rate wrong without failing: ids, labels and quotes in the wrong shape."""
    problems = [] if golden["source"].get("filename") else ["no source.filename"]
    ids = [q["id"] for q in golden["questions"]]
    problems += [f"duplicate id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for q in golden["questions"]:
        if q.get("answerable", True):
            if not isinstance(q.get("page_label"), str):  # a JSON number never equals the stored text label
                problems.append(f"{q['id']}: page_label is not a string")
            if not str(q.get("quote", "")).strip():
                problems.append(f"{q['id']}: empty quote")
    return problems


def test_golden_json_is_well_formed():
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))

    assert golden_problems(golden) == []
    assert sum(q.get("answerable", True) for q in golden["questions"]) >= 10


def test_golden_problems_catches_bad_entries():
    bad = {
        "source": {},
        "questions": [
            {"id": "q01", "question": "a?", "page_label": 12, "quote": "x"},
            {"id": "q01", "question": "b?", "page_label": "3", "quote": "  "},
        ],
    }

    assert golden_problems(bad) == [
        "no source.filename", "duplicate id q01", "q01: page_label is not a string", "q01: empty quote",
    ]
