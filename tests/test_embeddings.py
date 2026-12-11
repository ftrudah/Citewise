import importlib
from types import SimpleNamespace

import pytest
import voyageai

from citewise import config, embeddings


class FakeClient:
    """Stands in for voyageai.Client: one vector per text, [float(text)], so order is checkable."""

    def __init__(self, drop=0):
        self.calls = []
        self.drop = drop  # vectors to leave out of each response

    def embed(self, texts, **kwargs):
        self.calls.append((list(texts), kwargs))
        vectors = [[float(t)] for t in texts]
        return SimpleNamespace(embeddings=vectors[: len(vectors) - self.drop])


@pytest.fixture
def no_real_client(monkeypatch):
    """Record every voyageai.Client(...) and give back a module with an empty client cache."""
    created = []

    def fake_client(**kwargs):
        created.append(kwargs)
        return FakeClient()

    monkeypatch.setattr(voyageai, "Client", fake_client)
    module = importlib.reload(embeddings)
    yield module, created
    importlib.reload(embeddings)  # drop any client cached with the patched Client


def test_batches_of_128_in_order():
    client = FakeClient()
    texts = [str(i) for i in range(300)]

    vectors = embeddings.embed_documents(texts, client=client)

    assert [len(batch) for batch, _ in client.calls] == [128, 128, 44]
    assert [t for batch, _ in client.calls for t in batch] == texts
    assert vectors == [[float(i)] for i in range(300)]


def test_every_call_passes_model_type_dimension_and_no_truncation():
    client = FakeClient()

    embeddings.embed_documents([str(i) for i in range(300)], client=client)

    for _, kwargs in client.calls:
        assert kwargs == {
            "model": config.EMBEDDING_MODEL,
            "input_type": "document",
            "output_dimension": config.EMBEDDING_DIM,
            "truncation": False,
        }


def test_missing_key_names_the_variable_and_never_a_value(no_real_client, monkeypatch):
    module, created = no_real_client
    monkeypatch.setattr(config, "VOYAGE_API_KEY", None)
    monkeypatch.setenv("VOYAGE_API_KEY", "sk-should-never-appear")  # voyageai's own fallback

    with pytest.raises(RuntimeError) as err:
        module.embed_documents(["a"])

    assert "VOYAGE_API_KEY" in str(err.value)
    assert "sk-should-never-appear" not in str(err.value)
    assert created == []


def test_import_creates_no_client(no_real_client):
    _, created = no_real_client
    assert created == []


def test_client_gets_key_and_attempts_from_config(no_real_client, monkeypatch):
    module, created = no_real_client
    monkeypatch.setattr(config, "VOYAGE_API_KEY", "test-key")

    module.embed_documents(["1"])
    module.embed_documents(["2"])

    assert created == [{"api_key": "test-key", "max_retries": config.EMBED_MAX_ATTEMPTS}]


def test_wrong_vector_count_raises():
    with pytest.raises(RuntimeError, match="1 vectors for 2 texts"):
        embeddings.embed_documents(["1", "2"], client=FakeClient(drop=1))


def test_empty_input_returns_empty_and_needs_no_client(no_real_client, monkeypatch):
    module, created = no_real_client
    monkeypatch.setattr(config, "VOYAGE_API_KEY", None)

    assert module.embed_documents([]) == []
    assert created == []


def test_embed_query_sends_one_text_as_query():
    client = FakeClient()

    vector = embeddings.embed_query("7", client=client)

    assert client.calls == [
        (
            ["7"],
            {
                "model": config.EMBEDDING_MODEL,
                "input_type": "query",
                "output_dimension": config.EMBEDDING_DIM,
                "truncation": False,
            },
        )
    ]
    assert vector == [7.0]


def test_embed_query_shares_the_cached_client(no_real_client, monkeypatch):
    module, created = no_real_client
    monkeypatch.setattr(config, "VOYAGE_API_KEY", "test-key")

    module.embed_documents(["1"])
    module.embed_query("2")

    assert created == [{"api_key": "test-key", "max_retries": config.EMBED_MAX_ATTEMPTS}]
