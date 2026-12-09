import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import FinishReason, LLMRequest, Message
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE

from tests.contract.helpers import (
    FAKE_ENV,
    read_fixture,
    transport_returning,
    transport_sequence,
)


def request() -> LLMRequest:
    return LLMRequest(
        messages=(Message("user", "甲 2 批，乙 2 批，目标值 10 万元"),),
        system="你是解释员",
        max_tokens=600,
        model="domestic-model",
        metadata={"run_id": "run-4"},
    )


def test_complete_streams_and_merges_usage():
    transport = transport_returning(read_fixture("openai_stream.sse"))
    client = LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV)
    response = client.complete(request())
    assert response.text == "甲可以再做 1 批，因为机时还剩 1。"
    assert response.finish_reason is FinishReason.STOP
    assert response.usage.total_tokens == 69
    assert response.provider == OPENAI_COMPATIBLE.name
    assert response.latency_ms >= 0


def test_openai_headers_use_bearer_and_correct_endpoint():
    seen = {}
    transport = transport_returning(read_fixture("openai_stream.sse"))
    original = transport._client

    def spy(method, url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=dict(headers or {}))
        return original.stream(method, url, headers=headers, json=json, timeout=timeout)

    transport._client = type("S", (), {"stream": staticmethod(spy)})()  # type: ignore[assignment]
    LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV).complete(request())
    assert seen["url"].endswith("/chat/completions")
    assert seen["headers"]["authorization"].startswith("Bearer ")


def test_anthropic_headers_and_endpoint():
    seen = {}
    transport = transport_returning(read_fixture("anthropic_stream.sse"))
    original = transport._client

    def spy(method, url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=dict(headers or {}))
        return original.stream(method, url, headers=headers, json=json, timeout=timeout)

    transport._client = type("S", (), {"stream": staticmethod(spy)})()  # type: ignore[assignment]
    LLMClient(ANTHROPIC_COMPATIBLE, transport, FAKE_ENV).complete(request())
    assert seen["url"].endswith("/messages")
    assert seen["headers"]["anthropic-version"]
    assert "authorization" not in seen["headers"]


def test_auth_error_is_not_retried():
    calls: list[dict] = []
    transport = transport_returning(
        '{"error":{"type":"authentication_error"}}', status=401, calls=calls
    )
    client = LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV)
    with pytest.raises(LLMError) as info:
        client.complete(request())
    assert info.value.code is LLMErrorCode.AUTH
    assert info.value.retryable is False
    assert len(calls) == 1


def test_rate_limit_is_retried_then_succeeds():
    calls: list[dict] = []
    transport = transport_sequence(
        [
            (429, '{"error":{"type":"rate_limit_error"}}'),
            (200, read_fixture("openai_stream.sse")),
        ],
        calls=calls,
    )
    delays: list[float] = []
    transport.sleep = delays.append
    response = LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV).complete(request())
    assert response.text.startswith("甲可以再做")
    assert len(calls) == 2
    total_wait = sum(delays)
    assert delays and 2.0 <= total_wait <= 2.6, "退避是分段睡的，但总时长仍应是 2s 起"


def test_cancel_stops_the_stream():
    transport = transport_returning(read_fixture("openai_stream.sse"))
    client = LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV)
    with pytest.raises(LLMError) as info:
        list(client.stream(request(), should_stop=lambda: True))
    assert info.value.code is LLMErrorCode.CANCELED
