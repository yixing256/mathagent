"""边界与故障：这些是评审最容易漏、线上最容易疼的地方。

覆盖：附件没能力必须拒绝、没有 usage 事件也不崩、流到一半断线不重试且保留半句、
协议错误不重试、流式用的是 300s 空闲预算。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import (
    Attachment,
    Capability,
    ChunkKind,
    LLMRequest,
    Message,
    Usage,
)
from mathagent.ai.errors import LLMError, LLMErrorCode, UnsupportedCapability
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE
from mathagent.ai.transport import STREAM_IDLE_TIMEOUT, Transport
from mathagent.services.explain_result import ExplainService

from tests.contract.helpers import (
    FAKE_ENV,
    profile_with,
    read_fixture,
    transport_returning,
)


def profile_with_model(profile=OPENAI_COMPATIBLE):
    """Test profile: an empty model name is rejected locally, so fill a fake one."""
    return dataclasses.replace(profile, default_model="test-model")


def request(**kwargs) -> LLMRequest:
    base = dict(messages=(Message("user", "甲 2 批"),), model="m", metadata={"run_id": "run-4"})
    base.update(kwargs)
    return LLMRequest(**base)  # type: ignore[arg-type]


class _Response:
    def __init__(self, lines: list[str], fail_after: int | None, status: int = 200):
        self.status_code = status
        self._lines = lines
        self._fail_after = fail_after
        self.text = ""

    def read(self) -> None:
        return None

    def iter_lines(self) -> Iterator[str]:
        for index, line in enumerate(self._lines):
            if self._fail_after is not None and index >= self._fail_after:
                raise httpx.ReadError("connection dropped mid-stream")
            yield line


class _Ctx:
    def __init__(self, response: _Response):
        self._response = response

    def __enter__(self) -> _Response:
        return self._response

    def __exit__(self, *exc: object) -> None:
        return None


class _FakeClient:
    """模拟 httpx.Client，可在流的中途抛网络错误。"""

    def __init__(self, lines: list[str], fail_after: int | None = None):
        self.lines = lines
        self.fail_after = fail_after
        self.calls = 0

    def stream(self, *args: object, **kwargs: object) -> _Ctx:
        self.calls += 1
        return _Ctx(_Response(self.lines, self.fail_after))

    def close(self) -> None:
        return None


def test_attachments_are_refused_when_vision_is_unknown():
    # deepseek-flash 实测支持图片；这里把这一维退回「没确认过」，验证仍然拦得住
    unknown_vision = profile_with(OPENAI_COMPATIBLE, vision=Capability.UNKNOWN)
    transport = transport_returning(read_fixture("openai_stream.sse"))
    client = LLMClient(unknown_vision, transport, FAKE_ENV)
    req = request(
        messages=(
            Message(
                "user",
                "看这张图",
                (Attachment(mime="image/png", data_url="data:image/png;base64,AA"),),
            ),
        )
    )
    with pytest.raises(UnsupportedCapability) as info:
        list(client.stream(req))
    assert info.value.code is LLMErrorCode.INVALID_REQUEST


def test_stream_without_usage_still_succeeds():
    body = (
        'data: {"choices":[{"delta":{"content":"可以"}}]}\n\n'
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
        "data: [DONE]\n\n"
    )
    client = LLMClient(profile_with_model(OPENAI_COMPATIBLE), transport_returning(body), FAKE_ENV)
    response = client.complete(request())
    assert response.text == "可以"
    assert response.usage == Usage()


def test_mid_stream_break_keeps_partial_text_and_does_not_retry():
    lines = [
        'data: {"choices":[{"delta":{"content":"甲可以"}}]}',
        'data: {"choices":[{"delta":{"content":"再做"}}]}',
    ]
    fake = _FakeClient(lines, fail_after=1)
    transport = Transport(client=fake)  # type: ignore[arg-type]
    svc = ExplainService(LLMClient(profile_with_model(), transport, FAKE_ENV))

    run: dict[str, Any] = {
        "run_id": "run-9",
        "objective": "最大化利润",
        "status": "optimal",
        "variables": [{"name": "甲", "value": 2, "unit": "批"}],
    }
    outcome = svc.explain(run)
    assert outcome.status == "error", "契约只有 ok/error/canceled，断流属于 error"
    assert outcome.text == "甲可以", "已经收到的半句要保留给界面"
    assert outcome.code == LLMErrorCode.NETWORK.value
    assert fake.calls == 1, "已经吐过正文就不该重试，否则用户会看到重复内容"
    assert run["explanations"][0]["text"] == "甲可以"


def test_protocol_error_is_not_retried():
    calls: list[dict] = []
    body = 'data: {"choices":[{"delta":{"content":"x"}}]}\n\ndata: {not json}\n\n'
    transport = transport_returning(body, calls=calls)
    client = LLMClient(profile_with_model(), transport, FAKE_ENV)
    with pytest.raises(LLMError) as info:
        list(client.stream(request()))
    assert info.value.code is LLMErrorCode.PROTOCOL
    assert len(calls) == 1


def test_stream_uses_idle_budget_not_request_budget():
    seen: dict[str, float] = {}
    transport = transport_returning(read_fixture("openai_stream.sse"))
    original = transport._client

    def spy(method, url, headers=None, json=None, timeout=None):
        seen["read"] = float(timeout.read)
        return original.stream(method, url, headers=headers, json=json, timeout=timeout)

    transport._client = type("S", (), {"stream": staticmethod(spy)})()  # type: ignore[assignment]
    LLMClient(profile_with_model(), transport, FAKE_ENV).complete(request(timeout_s=120.0))
    assert seen["read"] >= STREAM_IDLE_TIMEOUT


def test_unsupported_capability_refuses_before_any_request():
    calls: list[dict] = []
    transport = transport_returning(read_fixture("anthropic_stream.sse"), calls=calls)
    client = LLMClient(profile_with_model(ANTHROPIC_COMPATIBLE), transport, FAKE_ENV)
    with pytest.raises(UnsupportedCapability):
        list(client.stream(request(response_format={"type": "json_object"})))
    assert calls == [], "能力矩阵拒绝时不应发出任何请求"


def test_supported_capability_is_actually_sent():
    calls: list[dict] = []
    transport = transport_returning(read_fixture("openai_stream.sse"), calls=calls)
    # 两层矩阵：字段发不发由「这个模型实测过什么」决定，所以用一个实测过的模型
    client = LLMClient(
        dataclasses.replace(OPENAI_COMPATIBLE, default_model="deepseek-flash"),
        transport,
        FAKE_ENV,
    )
    list(client.stream(request(model="deepseek-flash", response_format={"type": "json_object"})))
    assert calls, "json_mode 在 deepseek-flash 的模型表里实测支持，就应当真的发出去"


def test_chunk_kinds_are_only_the_four_contract_kinds():
    chunks = list(
        LLMClient(
            OPENAI_COMPATIBLE,
            transport_returning(read_fixture("openai_stream.sse")),
            FAKE_ENV,
        ).stream(request())
    )
    assert {c.kind for c in chunks} <= {
        ChunkKind.TEXT_DELTA,
        ChunkKind.TOOL_DELTA,
        ChunkKind.USAGE,
        ChunkKind.DONE,
    }
