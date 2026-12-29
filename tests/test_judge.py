"""evals/judge.py. No network: the Anthropic SDK is real, but its HTTP transport is a fake."""

import asyncio
import inspect
import importlib
import json
import logging
import os
import threading
from collections import Counter

import pytest

ragas = pytest.importorskip("ragas", reason="needs requirements-evals.txt")

import anthropic
import httpx2

from citewise import config
from evals import run_evals
from evals import judge  # before ragas._analytics, which caches the opt-out on first use
from ragas import _analytics
from ragas.metrics.collections import AnswerRelevancy, ContextPrecision, ContextRecall, Faithfulness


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


def test_a_shell_setting_cannot_turn_analytics_back_on(monkeypatch):
    monkeypatch.setenv("RAGAS_DO_NOT_TRACK", "false")

    importlib.reload(judge)

    assert os.environ["RAGAS_DO_NOT_TRACK"] == "true"


def test_recorded_ragas_version_is_the_installed_one():
    assert ragas.__version__ == config.RAGAS_VERSION


def test_voyage_embeddings_call_embed_once_per_text():
    calls, threads = [], []

    def embed(text):
        calls.append(text)
        threads.append(threading.current_thread())
        return [float(len(text))]

    embeddings = judge.VoyageEmbeddings(embed=embed)

    assert embeddings.embed_text("abc") == [3.0]
    assert asyncio.run(embeddings.aembed_text("abcd")) == [4.0]
    assert calls == ["abc", "abcd"]
    assert threads[1] is not threading.current_thread()  # the async path must not block the event loop


def test_build_metrics_shares_one_judge_and_makes_no_call():
    requests = []

    metrics = judge.build_metrics(client=fake_client({}, requests))

    assert {name: type(m) for name, m in metrics.items()} == {
        "faithfulness": Faithfulness, "answer_relevancy": AnswerRelevancy,
        "context_precision": ContextPrecision, "context_recall": ContextRecall}
    # Both spec options, (a) and (b), gate at least these two.
    assert {"faithfulness", "answer_relevancy"} <= set(config.EVAL_GATED_METRICS) <= set(metrics)
    assert len({id(m.llm) for m in metrics.values()}) == 1
    assert isinstance(metrics["answer_relevancy"].embeddings, judge.VoyageEmbeddings)
    embed = metrics["answer_relevancy"].embeddings._embed  # by name: test_embeddings.py reloads that module
    assert (embed.__module__, embed.__name__) == ("citewise.embeddings", "embed_query")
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
    assert body["output_config"] == {"effort": "low"}  # the owner's decision, so not read from config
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


def test_an_unparseable_reply_is_tried_four_times_at_most():
    requests = []
    metrics = judge.build_metrics(client=fake_client({"wrong": "shape"}, requests))

    with pytest.raises(Exception):
        asyncio.run(metrics["context_recall"].ascore(
            user_input="q?", retrieved_contexts=["context"], reference="reference"))

    assert len(requests) == 4  # the spec's worst-case cost depends on this


RECALL = {"user_input": "q?", "retrieved_contexts": ["context"], "reference": "reference"}
GOOD_REPLY = {"classifications": [{"statement": "s", "reason": "r", "attributed": 1}]}


def test_usage_counts_each_judge_reply():
    usage = Counter()
    metrics = judge.build_metrics(client=fake_client(GOOD_REPLY, []), usage=usage)

    asyncio.run(metrics["context_recall"].ascore(**RECALL))

    assert usage == {"requests": 1, "input_tokens": 1, "output_tokens": 1}


def test_usage_counts_every_parse_retry():
    usage = Counter()
    metrics = judge.build_metrics(client=fake_client({"wrong": "shape"}, []), usage=usage)

    with pytest.raises(Exception):
        asyncio.run(metrics["context_recall"].ascore(**RECALL))

    assert usage == {"requests": 4, "input_tokens": 4, "output_tokens": 4}


def test_a_reply_that_never_parses_logs_nothing(caplog):
    # run_evals prints one line per error, so instructor must not add its own.
    metrics = judge.build_metrics(client=fake_client({"wrong": "shape"}, []))

    with pytest.raises(Exception):
        asyncio.run(metrics["context_recall"].ascore(**RECALL))

    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_an_api_error_is_chained_to_the_error_ragas_raises():
    # run_evals names the cause's type, so a bad request or an outage can be told from a bad reply.
    error = {"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}}
    http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda request: httpx2.Response(400, json=error)))
    client = anthropic.AsyncAnthropic(api_key="test-key", http_client=http_client)

    with pytest.raises(Exception) as raised:
        asyncio.run(judge.build_metrics(client=client)["context_recall"].ascore(**RECALL))

    assert type(raised.value.__cause__).__name__ == "BadRequestError"
