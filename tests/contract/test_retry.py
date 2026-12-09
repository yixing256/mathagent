"""重试链路的两条硬约束：听服务端的 Retry-After；退避期间能取消。"""

from __future__ import annotations

import httpx
import mathagent.ai.transport as transport
import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import LLMRequest, Message
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.ai.transport import RETRY_AFTER_CAP, Transport, parse_retry_after

from tests.contract.helpers import FAKE_ENV, read_fixture


def request() -> LLMRequest:
    return LLMRequest(messages=(Message("user", "甲 2 批"),), model="m")


def client_with(responses: list[tuple[int, str, dict[str, str]]]):
    calls: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        status, body, headers = responses[min(len(calls), len(responses) - 1)]
        calls.append({"url": str(req.url), "body": req.content.decode()})
        return httpx.Response(status, text=body, headers=headers)

    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(handler)))
    return LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV), transport, calls


def test_retry_after_seconds_is_honoured():
    client, transport, calls = client_with(
        [
            (429, '{"error":"slow down"}', {"retry-after": "7"}),
            (200, read_fixture("openai_stream.sse"), {}),
        ]
    )
    slept: list[float] = []
    transport.sleep = slept.append
    client.complete(request())
    assert sum(slept) == pytest.approx(7.0, abs=0.3)
    assert len(calls) == 2


def test_retry_after_is_capped():
    client, transport, calls = client_with(
        [
            (503, "busy", {"retry-after": "3600"}),
            (200, read_fixture("openai_stream.sse"), {}),
        ]
    )
    slept: list[float] = []
    transport.sleep = slept.append
    client.complete(request())
    assert sum(slept) <= RETRY_AFTER_CAP + 0.3, "再久也不该让用户干等一小时"


def test_garbage_retry_after_falls_back_to_exponential():
    client, transport, calls = client_with(
        [
            (429, "slow", {"retry-after": "not-a-number"}),
            (200, read_fixture("openai_stream.sse"), {}),
        ]
    )
    slept: list[float] = []
    transport.sleep = slept.append
    client.complete(request())
    assert 2.0 <= sum(slept) <= 2.6


def test_retry_after_http_date_is_parsed():
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") is not None
    assert parse_retry_after("-5") == 0.0


def test_cancel_during_backoff_stops_before_second_request():
    client, transport, calls = client_with(
        [
            (429, "slow", {"retry-after": "5"}),
            (200, read_fixture("openai_stream.sse"), {}),
        ]
    )
    ticks = {"n": 0}

    def should_stop() -> bool:
        ticks["n"] += 1
        return ticks["n"] > 3  # 睡了几小步之后用户点了取消

    with pytest.raises(LLMError) as info:
        list(client.stream(request(), should_stop))
    assert info.value.code is LLMErrorCode.CANCELED
    assert len(calls) == 1, "取消之后不该再发第二次请求"


def test_transport_wait_checks_stop_immediately():
    transport = Transport(client=httpx.Client(transport=httpx.MockTransport(lambda r: None)))  # type: ignore[arg-type]
    with pytest.raises(LLMError) as info:
        transport.wait(1.0, lambda: True)
    assert info.value.code is LLMErrorCode.CANCELED


def test_stream_headers_are_never_logged_in_errors():
    client, transport, calls = client_with(
        [(401, '{"error":"bad key sk-fake-fixture-value3210"}', {})]
    )
    with pytest.raises(LLMError) as info:
        list(client.stream(request()))
    assert "sk-fake-fixture-value3210" not in info.value.detail


def test_connect_timeout_is_ten_seconds() -> None:
    """角色包 §5 写的是连接 10 秒，不改规则就照做。"""
    assert transport.CONNECT_TIMEOUT == 10.0


def test_connect_timeout_is_not_retried() -> None:
    """端口写错就是连不上：重试只是再等一个 10 秒，直接报错更快。"""

    class _Client:
        def stream(self, *args: object, **kwargs: object) -> object:
            request = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
            raise httpx.ConnectTimeout("timed out", request=request)

    fake = Transport()
    fake._client = _Client()  # type: ignore[assignment]
    with pytest.raises(LLMError) as info:
        list(fake.stream_lines("https://example.invalid/v1/chat/completions", {}, {}))
    assert info.value.code is LLMErrorCode.NETWORK
    assert info.value.retryable is False


def test_dns_failure_is_not_retried() -> None:
    """域名写错就该立刻说，不要试三次才告诉用户。"""

    class _Client:
        def stream(self, *args: object, **kwargs: object) -> object:
            request = httpx.Request("POST", "https://no-such-host.invalid/v1/chat/completions")
            raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)

    fake = Transport()
    fake._client = _Client()  # type: ignore[assignment]
    with pytest.raises(LLMError) as info:
        list(fake.stream_lines("https://no-such-host.invalid/v1/chat/completions", {}, {}))
    assert info.value.code is LLMErrorCode.NETWORK
    assert info.value.retryable is False, "解析失败重试没有意义"


def test_connect_failure_is_not_retried() -> None:
    """端口写错（连不上）也别试三次：用户改的是地址，不是等网络恢复。"""

    class _Client:
        def stream(self, *args: object, **kwargs: object) -> object:
            request = httpx.Request("POST", "https://api.deepseek.com:9/v1/chat/completions")
            raise httpx.ConnectError("Connection refused", request=request)

    fake = Transport()
    fake._client = _Client()  # type: ignore[assignment]
    with pytest.raises(LLMError) as info:
        list(fake.stream_lines("https://api.deepseek.com:9/v1/chat/completions", {}, {}))
    assert info.value.code is LLMErrorCode.NETWORK
    assert info.value.retryable is False, "连接阶段失败重试没有意义"
