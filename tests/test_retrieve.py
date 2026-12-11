from contextlib import contextmanager
from uuid import UUID

import pytest

from citewise import config, retrieve
from citewise.retrieve import RetrievedChunk

OWNER = UUID("00000000-0000-0000-0000-000000000001")
DOC = UUID("00000000-0000-0000-0000-0000000000d0")


def chunk(chunk_id, score):
    return RetrievedChunk(chunk_id, DOC, "a.pdf", chunk_id, str(chunk_id), f"text {chunk_id}", score)


class FakeEmbed:
    def __init__(self):
        self.calls = []

    def __call__(self, text):
        self.calls.append(text)
        return [0.1, 0.2]


class FakeConnect:
    def __init__(self):
        self.opened = 0
        self.conn = object()

    @contextmanager
    def __call__(self):
        self.opened += 1
        yield self.conn


@pytest.fixture
def fakes(monkeypatch):
    embed, connect, leg_calls = FakeEmbed(), FakeConnect(), []
    rows = [chunk(7, 0.9), chunk(3, 0.8)]

    def fake_vector_leg(conn, vector, owner_id, n):
        leg_calls.append((conn, vector, owner_id, n))
        return rows

    monkeypatch.setattr(retrieve, "_vector_leg", fake_vector_leg)
    return embed, connect, leg_calls, rows


@pytest.fixture
def keyword_leg(monkeypatch):
    calls, result = [], [chunk(5, 0.4), chunk(2, 0.1)]

    def fake_keyword_leg(conn, query, owner_id, n, any_term):
        calls.append((conn, query, owner_id, n, any_term))
        return result

    monkeypatch.setattr(retrieve, "_keyword_leg", fake_keyword_leg)
    return calls, result


@pytest.mark.parametrize(
    "query, mode, k",
    [
        ("", "vector", 5),
        ("   \n\t", "vector", 5),
        ("a" * (config.MAX_QUERY_CHARS + 1), "vector", 5),
        ("a\x00b", "vector", 5),
        ("museum \ud800", "vector", 5),  # lone surrogate: psycopg can't encode it as UTF-8
        ("museum", "semantic", 5),
        ("museum", "vector", 0),
        ("museum", "vector", -1),
    ],
)
def test_bad_input_raises_before_any_call(fakes, query, mode, k):
    embed, connect, leg_calls, _ = fakes

    with pytest.raises(ValueError):
        retrieve.retrieve(query, OWNER, mode, k, embed=embed, connect=connect)

    assert embed.calls == [] and connect.opened == 0 and leg_calls == []


def test_query_of_exactly_max_chars_is_allowed(fakes):
    embed, connect, _, rows = fakes
    query = "a" * config.MAX_QUERY_CHARS

    assert retrieve.retrieve(query, OWNER, "vector", embed=embed, connect=connect) == rows


def test_vector_mode_embeds_once_and_asks_the_leg_for_k(fakes):
    embed, connect, leg_calls, rows = fakes

    result = retrieve.retrieve("Who trains docents?", OWNER, "vector", 3, embed=embed, connect=connect)

    assert embed.calls == ["Who trains docents?"]
    assert leg_calls == [(connect.conn, [0.1, 0.2], OWNER, 3)]
    assert result == rows


def test_keyword_mode_never_embeds_and_asks_the_leg_for_k(fakes, keyword_leg):
    embed, connect, _, _ = fakes
    calls, rows = keyword_leg

    result = retrieve.retrieve("docent training", OWNER, "keyword", 3, embed=embed, connect=connect)

    assert embed.calls == []
    assert calls == [(connect.conn, "docent training", OWNER, 3, False)]
    assert result == rows


def test_keyword_mode_with_no_matches_returns_empty(fakes, keyword_leg):
    embed, connect, _, _ = fakes
    _, rows = keyword_leg
    rows.clear()  # the leg finds nothing, as for a stopword-only query

    assert retrieve.retrieve("what is it", OWNER, "keyword", embed=embed, connect=connect) == []


def ids(chunks):
    return [c.chunk_id for c in chunks]


def test_rrf_lesson_example_chunk_in_both_legs_wins():
    vector = [chunk(14, 0.9), chunk(9, 0.8)]
    keyword = [chunk(9, 3.0), chunk(1, 2.0), chunk(14, 1.0)]

    fused = retrieve.rrf([vector, keyword], k=5)

    assert ids(fused)[:2] == [9, 14]
    assert fused[0].score == pytest.approx(1 / 62 + 1 / 61)
    assert fused[1].score == pytest.approx(1 / 61 + 1 / 63)


def test_rrf_chunk_in_one_leg_scores_one_over_rrf_k_plus_rank():
    fused = retrieve.rrf([[chunk(4, 0.9), chunk(8, 0.5)], [chunk(4, 1.0)]], k=5)

    assert ids(fused) == [4, 8]
    assert fused[1].score == pytest.approx(1 / (config.RRF_K + 2))


def test_rrf_ties_break_by_chunk_id():
    fused = retrieve.rrf([[chunk(30, 0.9)], [chunk(10, 0.1)], [chunk(20, 0.5)]], k=5)

    assert ids(fused) == [10, 20, 30]


def test_rrf_keeps_k():
    leg = [chunk(i, 1.0 - i / 10) for i in range(1, 8)]

    assert ids(retrieve.rrf([leg], k=3)) == [1, 2, 3]


def test_rrf_with_an_empty_leg_keeps_the_other_order():
    vector = [chunk(7, 0.9), chunk(3, 0.8), chunk(5, 0.7)]

    fused = retrieve.rrf([vector, []], k=5)

    assert ids(fused) == [7, 3, 5]
    assert [c.score for c in fused] == pytest.approx([1 / 61, 1 / 62, 1 / 63])


def test_hybrid_embeds_once_asks_each_leg_for_candidates_and_fuses(fakes, keyword_leg):
    embed, connect, vector_calls, vector_rows = fakes
    keyword_calls, keyword_rows = keyword_leg

    result = retrieve.retrieve("patient history", OWNER, "hybrid", 3, embed=embed, connect=connect)

    assert embed.calls == ["patient history"]
    assert vector_calls == [(connect.conn, [0.1, 0.2], OWNER, config.CANDIDATES_PER_LEG)]
    assert keyword_calls == [(connect.conn, "patient history", OWNER, config.CANDIDATES_PER_LEG, False)]
    assert connect.opened == 1
    assert result == retrieve.rrf([vector_rows, keyword_rows], 3)


def test_hybrid_with_no_keyword_matches_returns_the_vector_order(fakes, keyword_leg):
    embed, connect, _, vector_rows = fakes
    _, keyword_rows = keyword_leg
    keyword_rows.clear()  # as for a stopword-only query

    result = retrieve.retrieve("what is it", OWNER, "hybrid", embed=embed, connect=connect)

    assert ids(result) == ids(vector_rows)
    assert [c.score for c in result] == pytest.approx([1 / 61, 1 / 62])


@pytest.mark.parametrize("mode", ["keyword", "hybrid"])
def test_any_term_reaches_the_keyword_leg(fakes, keyword_leg, mode):  # temporary: the AND/OR comparison in T8
    embed, connect, _, _ = fakes
    calls, _ = keyword_leg

    retrieve.retrieve("patient history", OWNER, mode, any_term=True, embed=embed, connect=connect)

    assert [call[-1] for call in calls] == [True]
