"""流式总时长预算：空闲超时防卡死，总预算防"慢慢磨"（角色包 §5 的超时约定之外的安全网）。"""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
from mathagent.ai.client import TOTAL_STREAM_BUDGET, LLMClient
from mathagent.ai.contracts import ChunkKind, LLMRequest, Message
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import OPENAI_COMPATIBLE

ENV = {
    "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE": "sk-FAKE-not-a-real-key",
    "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "https://example.invalid",
}


class DrippingTransport:
    """每 20 毫秒吐一个字，模拟"服务不卡死但永远说不完"。"""

    def __init__(self, count: int = 200) -> None:
        self.count = count

    def stream_lines(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout_s: float,
        should_stop: object = None,
        on_ready: object = None,
    ) -> Iterator[str]:
        yield 'data: {"choices":[{"delta":{"content":"起"}}]}'
        for _ in range(self.count):
            time.sleep(0.02)
            yield 'data: {"choices":[{"delta":{"content":"字"}}]}'
        yield "data: [DONE]"

    def wait(self, delay: float, should_stop: object = None) -> None:
        return None


def make(env: dict[str, str] | None = None) -> tuple[LLMClient, DrippingTransport]:
    transport = DrippingTransport()
    merged = dict(ENV)
    merged.update(env or {})
    return LLMClient(OPENAI_COMPATIBLE, transport, merged), transport  # type: ignore[arg-type]


def request() -> LLMRequest:
    return LLMRequest(
        messages=(Message(role="user", text="解释一下"),),
        stream=True,
        model="test-model",
    )


def test_total_budget_stops_a_dripping_stream() -> None:
    client, _ = make({"MATHAGENT_LLM_TOTAL_TIMEOUT_S": "0.1"})
    seen: list[str] = []
    with pytest.raises(LLMError) as info:
        for chunk in client.stream(request()):
            if chunk.kind is ChunkKind.TEXT_DELTA:
                seen.append(chunk.text)

    assert info.value.code is LLMErrorCode.NETWORK
    assert "太久" in info.value.user_message
    assert info.value.retryable is False, "总预算耗尽后不该再重试"
    assert seen, "已经收到的字不能丢"


def test_bad_budget_value_falls_back_to_default() -> None:
    client, _ = make({"MATHAGENT_LLM_TOTAL_TIMEOUT_S": "不是数字"})
    assert client._total_budget == TOTAL_STREAM_BUDGET


def test_zero_or_negative_budget_falls_back_to_default() -> None:
    for raw in ("0", "-5"):
        client, _ = make({"MATHAGENT_LLM_TOTAL_TIMEOUT_S": raw})
        assert client._total_budget == TOTAL_STREAM_BUDGET


def test_fast_stream_is_not_cut() -> None:
    client, _ = make({"MATHAGENT_LLM_TOTAL_TIMEOUT_S": "30"})
    text = "".join(
        chunk.text for chunk in client.stream(request()) if chunk.kind is ChunkKind.TEXT_DELTA
    )
    assert text.startswith("起")


@pytest.mark.parametrize("heartbeat", [False, True])
def test_pending_network_read_can_be_interrupted(
    monkeypatch: pytest.MonkeyPatch, heartbeat: bool
) -> None:
    import asyncio

    import httpx
    from mathagent.ai.transport import Transport

    closed = False

    class WaitingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(0.01 if heartbeat else 5.0)
                yield b": keepalive\n\n"

        async def aclose(self) -> None:
            nonlocal closed
            closed = True

    mock = httpx.MockTransport(lambda req: httpx.Response(200, stream=WaitingStream()))
    network_client = httpx.AsyncClient(transport=mock)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: network_client)
    transport = Transport()
    env = {**ENV, "MATHAGENT_LLM_TOTAL_TIMEOUT_S": "0.15" if heartbeat else "10"}
    client = LLMClient(OPENAI_COMPATIBLE, transport, env)
    started = time.monotonic()
    with pytest.raises(LLMError) as error:
        list(client.stream(request(), lambda: not heartbeat and time.monotonic() - started > 0.15))
    assert error.value.code == (LLMErrorCode.NETWORK if heartbeat else LLMErrorCode.CANCELED)
    assert closed and time.monotonic() - started < 1
