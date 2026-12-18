"""answer.py. Chunk text is adapted from CDC's public-domain falls care plan (evals/golden.json)."""

from uuid import UUID

import pytest

from citewise.answer import NOT_IN_DOCUMENT, UNVERIFIED_WARNING, AnswerError, verify_citations
from citewise.retrieve import RetrievedChunk

DOC = UUID("00000000-0000-0000-0000-0000000000d0")
FILE = "cdc_coordinated_care_plan_falls_2021.pdf"

TUG = RetrievedChunk(
    11, DOC, FILE, 42, "42",
    "Timed Up and Go (TUG) Test\nA time of 12 seconds or greater\nindicates an increased risk of falls.", 0.9,
)
ORTHOSTATIC = RetrievedChunk(
    12, DOC, FILE, 44, "44",
    "Orthostatic hypotension is deﬁned as a drop in systolic\nblood pressure of ≥20 mm Hg on standing.", 0.8,
)
LENSES = RetrievedChunk(
    13, DOC, FILE, 47, "",  # a PDF page with no label of its own
    "If the patient’s glasses are bifocals, suggest they get single distance lenses to wear outside.", 0.7,
)
CHUNKS = [TUG, ORTHOSTATIC, LENSES]  # sent as S1, S2, S3


def raw(*citations, statement="A claim."):
    return {"answerable": True, "statements": [{"statement": statement, "citations": list(citations)}]}


def cite(source, quote):
    return {"source": source, "quote": quote}


def only_citation(answer):
    [statement] = answer.statements
    [citation] = statement.citations
    return citation


def test_exact_quote_verifies_and_carries_the_chunks_fields():
    answer = verify_citations(raw(cite("S1", "Timed Up and Go (TUG) Test")), CHUNKS)
    c = only_citation(answer)
    assert (c.verified, c.reason) == (True, None)
    assert (c.label, c.chunk_id, c.document_id, c.filename, c.page, c.page_label) == ("S1", 11, DOC, FILE, 42, "42")
    assert answer.warning is None


def test_quote_with_spaces_where_the_chunk_has_line_breaks_verifies():
    quote = "A time of 12 seconds or greater indicates an increased risk of falls."
    assert only_citation(verify_citations(raw(cite("S1", quote)), CHUNKS)).verified


def test_ligature_in_the_chunk_matches_plain_letters_and_symbols_are_kept():
    quote = "defined as a drop in systolic blood pressure of ≥20 mm Hg"
    assert only_citation(verify_citations(raw(cite("S2", quote)), CHUNKS)).verified


@pytest.mark.parametrize("source, quote", [
    ("S3", "If the patient's glasses are bifocals"),  # straight apostrophe; the chunk has a curly one
    ("S1", "a time of 12 seconds or greater"),  # case change
    ("S1", "A time of 12 seconds … risk of falls."),  # ellipsis skipping text
    ("S1", "A time of 13.5 seconds or greater"),  # not in the chunk at all
])
def test_anything_but_the_exact_text_fails(source, quote):
    c = only_citation(verify_citations(raw(cite(source, quote)), CHUNKS))
    assert (c.verified, c.reason) == (False, "quote not found")


def test_quote_must_be_in_the_cited_chunk_not_just_any_chunk():
    c = only_citation(verify_citations(raw(cite("S2", "A time of 12 seconds or greater")), CHUNKS))
    assert (c.verified, c.reason) == (False, "quote not found")


def test_label_that_was_not_sent_fails_with_no_chunk_fields():
    c = only_citation(verify_citations(raw(cite("S9", "A time of 12 seconds or greater")), CHUNKS))
    assert (c.verified, c.reason, c.label, c.quote) == (False, "unknown source", "S9", "A time of 12 seconds or greater")
    assert (c.chunk_id, c.document_id, c.filename, c.page, c.page_label) == (None, None, None, None, None)


def test_quote_under_the_minimum_words_fails_even_when_found():
    c = only_citation(verify_citations(raw(cite("S1", "12 seconds or")), CHUNKS))
    assert (c.verified, c.reason) == (False, "quote too short")


def test_quote_holding_an_unreadable_label_is_flagged():
    chunk = RetrievedChunk(14, DOC, FILE, 50, "50", "The score uses [rare character] as its unit of measure.", 0.5)
    c = only_citation(verify_citations(raw(cite("S1", "uses [rare character] as its unit")), [chunk]))
    assert c.verified and c.unreadable


def test_quote_without_a_label_is_not_flagged():
    assert not only_citation(verify_citations(raw(cite("S1", "Timed Up and Go (TUG) Test")), CHUNKS)).unreadable


def test_empty_page_label_falls_back_to_the_physical_page():
    quote = "suggest they get single distance lenses"
    assert only_citation(verify_citations(raw(cite("S3", quote)), CHUNKS)).page_label == "47"


def test_each_citation_in_a_statement_is_checked_against_its_own_chunk():
    answer = verify_citations(
        raw(cite("S1", "A time of 12 seconds or greater"), cite("S2", "A time of 12 seconds or greater")), CHUNKS
    )
    assert [(c.label, c.verified) for c in answer.statements[0].citations] == [("S1", True), ("S2", False)]
    assert answer.warning == UNVERIFIED_WARNING


def test_answer_text_joins_statements():
    two = {"answerable": True, "statements": [
        {"statement": "First.", "citations": [cite("S1", "Timed Up and Go (TUG) Test")]},
        {"statement": "Second.", "citations": [cite("S1", "Timed Up and Go (TUG) Test")]},
    ]}
    assert verify_citations(two, CHUNKS).text == "First. Second."


def test_unanswerable_has_no_statements_and_the_fixed_text():
    answer = verify_citations({"answerable": False, "statements": []}, CHUNKS)
    assert (answer.answerable, answer.statements, answer.warning) == (False, [], None)
    assert answer.text == NOT_IN_DOCUMENT


@pytest.mark.parametrize("bad", [
    [],  # not an object
    {"statements": []},  # answerable missing
    {"answerable": "yes", "statements": []},  # answerable not a bool
    {"answerable": True},  # statements missing
    {"answerable": True, "statements": "S1"},  # statements not a list
    {"answerable": False, "statements": [{"statement": "x", "citations": [cite("S1", "y")]}]},
    {"answerable": True, "statements": []},
    raw(cite("S1", "Timed Up and Go (TUG) Test"), statement=""),  # empty statement
    raw(cite("S1", "Timed Up and Go (TUG) Test"), statement=" \n"),  # whitespace-only statement
    raw(cite("S1", "Timed Up and Go (TUG) Test"), statement=7),  # statement not a string
    {"answerable": True, "statements": [{"statement": "x", "citations": []}]},  # no citations
    {"answerable": True, "statements": [{"statement": "x"}]},  # citations missing
    {"answerable": True, "statements": ["x"]},  # statement not an object
    raw("S1"),  # citation not an object
    raw({"source": "S1"}),  # quote missing
    raw(cite("S1", "")),  # empty quote
    raw(cite(1, "Timed Up and Go (TUG) Test")),  # label not a string
])
def test_unexpected_shape_raises_with_a_fixed_message(bad):
    with pytest.raises(AnswerError) as error:
        verify_citations(bad, CHUNKS)
    assert str(error.value) == "model returned an unexpected shape"
