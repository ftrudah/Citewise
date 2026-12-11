"""Turn text into Voyage vectors. The only module that calls Voyage."""

from functools import cache

import voyageai

from citewise import config


@cache
def _client() -> voyageai.Client:
    # voyageai would quietly fall back to the env var or a key file and fail only at the first embed.
    if not config.VOYAGE_API_KEY:
        raise RuntimeError("VOYAGE_API_KEY is not set; add it to .env")
    return voyageai.Client(api_key=config.VOYAGE_API_KEY, max_retries=config.EMBED_MAX_ATTEMPTS)


def embed_documents(texts: list[str], client: "voyageai.Client | None" = None) -> list[list[float]]:
    """One EMBEDDING_DIM vector per text, in order. Sent in batches of config.EMBED_BATCH_SIZE."""
    if not texts:
        return []
    if client is None:
        client = _client()
    vectors: list[list[float]] = []
    for start in range(0, len(texts), config.EMBED_BATCH_SIZE):
        batch = texts[start : start + config.EMBED_BATCH_SIZE]
        response = client.embed(
            batch,
            model=config.EMBEDDING_MODEL,
            input_type="document",
            output_dimension=config.EMBEDDING_DIM,
            truncation=False,
        )
        if len(response.embeddings) != len(batch):
            raise RuntimeError(f"Voyage returned {len(response.embeddings)} vectors for {len(batch)} texts")
        vectors.extend(response.embeddings)
    return vectors


def embed_query(text: str, client: "voyageai.Client | None" = None) -> list[float]:
    """One EMBEDDING_DIM vector for a search question (input_type="query")."""
    if client is None:
        client = _client()
    response = client.embed(
        [text],
        model=config.EMBEDDING_MODEL,
        input_type="query",
        output_dimension=config.EMBEDDING_DIM,
        truncation=False,
    )
    return response.embeddings[0]
