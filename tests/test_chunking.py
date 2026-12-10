import dataclasses
import importlib
import sys

import pytest
import tokenizers
import voyageai.util

import citewise
from citewise import config
from citewise.chunking import TOKENIZER_REPO, Chunk, chunk_pages
from citewise.extract import Page


def words(s):
    return len(s.split())


def numbered(prefix, n):
    return " ".join(f"{prefix}{i}" for i in range(1, n + 1))


def test_short_page_gives_one_chunk():
    text = numbered("w", 10)
    chunks = chunk_pages([Page(1, "1", text)], chunk_tokens=50, count_tokens=words)
    assert chunks == [Chunk(page=1, chunk_index=0, content=text, token_count=10)]


def test_long_page_splits_with_overlap():
    chunks = chunk_pages(
        [Page(1, "1", numbered("w", 120))], chunk_tokens=50, overlap=10, count_tokens=words
    )
    assert len(chunks) > 1
    assert all(c.token_count <= 50 for c in chunks)
    assert all(c.token_count == words(c.content) for c in chunks)

    covered = {w for c in chunks for w in c.content.split()}
    assert covered == set(numbered("w", 120).split())

    for a, b in zip(chunks, chunks[1:]):
        a_words, b_words = a.content.split(), b.content.split()
        assert a_words[-10:] == b_words[:10], (a.chunk_index, b.chunk_index)


def test_paragraph_breaks_are_preferred():
    first, second = numbered("a", 30), numbered("b", 30)
    chunks = chunk_pages(
        [Page(1, "1", f"{first}\n\n{second}")], chunk_tokens=40, overlap=0, count_tokens=words
    )
    assert [c.content for c in chunks] == [first, second]


def test_chunks_never_cross_pages_and_index_is_continuous():
    pages = [Page(1, "1", numbered("p", 60)), Page(2, "2", ""), Page(3, "3", numbered("q", 60))]
    chunks = chunk_pages(pages, chunk_tokens=20, overlap=5, count_tokens=words)

    assert 2 not in {c.page for c in chunks}
    page1 = set(numbered("p", 60).split())
    page3 = set(numbered("q", 60).split())
    for c in chunks:
        expected = page1 if c.page == 1 else page3
        assert set(c.content.split()) <= expected
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


@pytest.mark.parametrize("pages", [[], [Page(1, "1", ""), Page(2, "2", "")]])
def test_no_text_gives_no_chunks(pages):
    assert chunk_pages(pages, count_tokens=words) == []


def test_chunk_is_frozen():
    chunk = Chunk(page=1, chunk_index=0, content="x", token_count=1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        chunk.page = 2


def test_tokenizer_repo_matches_voyageai_client():
    assert TOKENIZER_REPO == f"{voyageai.util.HF_ORG}/{config.EMBEDDING_MODEL}"


def test_tokenizer_not_loaded_at_import_or_with_custom_counter(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tokenizer must not load")

    monkeypatch.setattr(tokenizers.Tokenizer, "from_pretrained", refuse)
    monkeypatch.setattr(citewise, "chunking", citewise.chunking)
    monkeypatch.delitem(sys.modules, "citewise.chunking")
    fresh = importlib.import_module("citewise.chunking")

    chunks = fresh.chunk_pages([Page(1, "1", "a b c")], count_tokens=words)
    assert [c.content for c in chunks] == ["a b c"]
