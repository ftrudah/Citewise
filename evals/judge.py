"""The Ragas metrics and their Claude judge. The only module that imports Ragas or builds the judge client.

Spec: docs/specs/evals.md. Needs requirements-evals.txt.
"""

import asyncio
import os
from collections.abc import Callable

os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")  # Ragas posts usage data otherwise; set before importing it

import anthropic
from ragas.embeddings.base import BaseRagasEmbedding
from ragas.llms import llm_factory
from ragas.metrics.collections import AnswerRelevancy, BaseMetric, ContextPrecision, ContextRecall, Faithfulness

from citewise import config
from citewise.embeddings import embed_query


class VoyageEmbeddings(BaseRagasEmbedding):
    """Ragas has no Voyage provider. Both texts answer relevancy compares are questions, so both use embed_query."""

    def __init__(self, embed: Callable[[str], list[float]] = embed_query):
        super().__init__()
        self._embed = embed

    def embed_text(self, text: str, **kwargs) -> list[float]:
        return self._embed(text)

    async def aembed_text(self, text: str, **kwargs) -> list[float]:
        return await asyncio.to_thread(self._embed, text)


def _client() -> anthropic.AsyncAnthropic:
    if not config.ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY is not set; add it to .env")
    return anthropic.AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)


def build_metrics(client: anthropic.AsyncAnthropic | None = None) -> dict[str, BaseMetric]:
    """The four Ragas metrics by name, sharing one judge. Makes no API call."""
    llm = llm_factory(
        config.JUDGE_MODEL,
        provider="anthropic",
        client=client or _client(),
        max_tokens=config.JUDGE_MAX_TOKENS,
        thinking={"type": "between_tools"},  # how Sonnet 5.5 turns thinking off
        output_config={"effort": config.JUDGE_EFFORT},
    )
    return {
        "faithfulness": Faithfulness(llm),
        "answer_relevancy": AnswerRelevancy(llm, VoyageEmbeddings(), strictness=config.RELEVANCY_STRICTNESS),
        "context_precision": ContextPrecision(llm),
        "context_recall": ContextRecall(llm),
    }
