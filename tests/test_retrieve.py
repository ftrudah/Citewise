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

    def fake_keyword_leg(conn, query, owner_id, n):
        calls.append((conn, query, owner_id, n))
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
    assert calls == [(connect.conn, "docent training", OWNER, 3)]
    assert result == rows


def test_keyword_mode_with_no_matches_returns_empty(fakes, keyword_leg):
    embed, connect, _, _ = fakes
    _, rows = keyword_leg
    rows.clear()  # the leg finds nothing, as for a stopword-only query

    assert retrieve.retrieve("what is it", OWNER, "keyword", embed=embed, connect=connect) == []


def test_hybrid_not_built_yet(fakes):  # temporary: T4 replaces this
    embed, connect, _, _ = fakes

    with pytest.raises(NotImplementedError):
        retrieve.retrieve("museum", OWNER, "hybrid", embed=embed, connect=connect)
