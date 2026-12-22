"""evals/judge.py. No network: the Anthropic SDK is real, but its HTTP transport is a fake."""

import asyncio
import inspect
import json
import os

import pytest

ragas = pytest.importorskip("ragas", reason="needs requirements-evals.txt")

import anthropic
import httpx2

from citewise import config
from evals import run_evals
from evals import judge  # before ragas._analytics, which caches the opt-out on first use
from ragas import _analytics


def fake_client(reply: dict, requests: list) -> anthropic.AsyncAnthropic:
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": config.JUDGE_MODEL,
            "content": [{"type": "text", "text": json.dumps(reply)}],
            "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
        })

    http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
    return anthropic.AsyncAnthropic(api_key="test-key", http_client=http_client)


def test_ragas_analytics_are_off():
    assert os.environ["RAGAS_DO_NOT_TRACK"] == "true"
    assert _analytics.do_not_track()


def test_recorded_ragas_version_is_the_installed_one():
    assert ragas.__version__ == config.RAGAS_VERSION


def test_voyage_embeddings_call_embed_once_per_text():
    calls = []

    def embed(text):
        calls.append(text)
        return [float(len(text))]

    embeddings = judge.VoyageEmbeddings(embed=embed)

    assert embeddings.embed_text("abc") == [3.0]
    assert asyncio.run(embeddings.aembed_text("abcd")) == [4.0]
    assert calls == ["abc", "abcd"]


def test_build_metrics_shares_one_judge_and_makes_no_call():
    requests = []

    metrics = judge.build_metrics(client=fake_client({}, requests))

    assert set(metrics) == {"faithfulness", "answer_relevancy", "context_precision", "context_recall"}
    assert set(config.EVAL_GATED_METRICS) <= set(metrics)
    assert len({id(m.llm) for m in metrics.values()}) == 1
    assert isinstance(metrics["answer_relevancy"].embeddings, judge.VoyageEmbeddings)
    assert metrics["answer_relevancy"].strictness == config.RELEVANCY_STRICTNESS
    assert requests == []


def test_judge_request_has_thinking_off_low_effort_and_no_sampling():
    requests = []
    reply = {"classifications": [{"statement": "s", "reason": "r", "attributed": 1}]}
    metrics = judge.build_metrics(client=fake_client(reply, requests))

    result = asyncio.run(metrics["context_recall"].ascore(
        user_input="q?", retrieved_contexts=["context"], reference="reference"))

    assert result.value == 1.0
    [body] = requests
    assert body["model"] == config.JUDGE_MODEL
    assert body["thinking"] == {"type": "between_tools"}
    assert body["output_config"] == {"effort": config.JUDGE_EFFORT}
    assert body["max_tokens"] == config.JUDGE_MAX_TOKENS
    assert not {"temperature", "top_p", "top_k", "tools", "tool_choice"} & set(body)


def test_missing_api_key_fails_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", None)

    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY is not set"):
        judge.build_metrics()


def test_run_evals_passes_each_real_metric_the_inputs_it_takes():
    metrics = judge.build_metrics(client=fake_client({}, []))

    taken = {name: set(inspect.signature(m.ascore).parameters) for name, m in metrics.items()}

    assert taken == {name: set(inputs) for name, inputs in run_evals.METRIC_INPUTS.items()}
