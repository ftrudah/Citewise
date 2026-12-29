"""The Ragas metrics and their Claude judge. The only module that imports Ragas or builds the judge client.

Spec: docs/specs/evals.md. Needs requirements-evals.txt.
"""

import asyncio
import logging
import os
from collections import Counter
from collections.abc import Callable

os.environ["RAGAS_DO_NOT_TRACK"] = "true"  # Ragas posts usage data otherwise; set before importing it

import anthropic
from ragas.embeddings.base import BaseRagasEmbedding
from ragas.llms import llm_factory
from ragas.metrics.collections import AnswerRelevancy, BaseMetric, ContextPrecision, ContextRecall, Faithfulness

from citewise import config
from citewise.embeddings import embed_query

# instructor logs its own line when a reply never parses; run_evals prints the one line we want.
logging.getLogger("instructor.v2.retry").setLevel(logging.CRITICAL)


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


def _count_usage(client: anthropic.AsyncAnthropic, usage: Counter) -> None:
    """Add up every reply's tokens. instructor calls create again for each retry, so retries count."""
    create = client.messages.create

    async def counted(*args, **kwargs):
        response = await create(*args, **kwargs)
        usage.update(requests=1, input_tokens=response.usage.input_tokens, output_tokens=response.usage.output_tokens)
        return response

    client.messages.create = counted


def build_metrics(
    client: anthropic.AsyncAnthropic | None = None, usage: Counter | None = None
) -> dict[str, BaseMetric]:
    """The four Ragas metrics by name, sharing one judge. Makes no API call."""
    client = client or _client()
    if usage is not None:
        _count_usage(client, usage)  # before llm_factory: instructor keeps the create it finds
    llm = llm_factory(
        config.JUDGE_MODEL,
        provider="anthropic",
        client=client,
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
