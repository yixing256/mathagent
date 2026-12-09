"""思考开关：默认关掉推理模型的思考，服务不认字段就自动退回。

背景（2026-12-01 实测 deepseek-flash）：同一个问题，思考开着输出 374 tokens、
关掉 45 tokens，其中 224 是用户看不见的 reasoning_content。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import ChunkKind, LLMRequest, Message
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE, ProviderProfile
from mathagent.ai.transport import Transport

from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning, transport_sequence

STREAM = "openai_stream.sse"
ANTHROPIC_STREAM = "anthropic_stream.sse"


def request() -> LLMRequest:
    return LLMRequest(messages=(Message("user", "hi"),), model="m", stream=True)


def make(
    transport: Transport,
    env: Mapping[str, str] | None = None,
    profile: ProviderProfile = OPENAI_COMPATIBLE,
) -> LLMClient:
    return LLMClient(profile, transport, env or FAKE_ENV)


def fixture_transport(fixture: str, calls: list[dict[str, Any]]) -> Transport:
    return transport_returning(read_fixture(fixture), 200, calls=calls)


def sent_payloads(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [json.loads(call["body"]) for call in calls]


def consume(client: LLMClient) -> str:
    text = ""
    for chunk in client.stream(request()):
        if chunk.kind is ChunkKind.TEXT_DELTA:
            text += chunk.text
    return text


def test_thinking_is_disabled_by_default():
    calls: list[dict[str, Any]] = []
    consume(make(fixture_transport(STREAM, calls)))
    assert sent_payloads(calls)[0]["thinking"] == {"type": "disabled"}


def test_thinking_never_leaves_payload_untouched():
    calls: list[dict[str, Any]] = []
    env = {**FAKE_ENV, "MATHAGENT_LLM_THINKING": "never"}
    consume(make(fixture_transport(STREAM, calls), env))
    assert "thinking" not in sent_payloads(calls)[0]


def test_thinking_can_be_switched_back_on():
    calls: list[dict[str, Any]] = []
    env = {**FAKE_ENV, "MATHAGENT_LLM_THINKING": "on"}
    consume(make(fixture_transport(STREAM, calls), env))
    assert sent_payloads(calls)[0]["thinking"] == {"type": "enabled"}


def test_unknown_field_falls_back_once_and_stays_off():
    """服务回 400 说参数不认识：去掉字段重发，之后一直不带，且不算重试次数。"""
    calls: list[dict[str, Any]] = []
    bad = json.dumps({"error": {"message": "Unrecognized request argument: thinking"}})
    good = read_fixture(STREAM)
    transport = transport_sequence([(400, bad), (200, good), (200, good)], calls)
    client = make(transport)

    assert consume(client).startswith("甲可以")
    payloads = sent_payloads(calls)
    assert payloads[0]["thinking"] == {"type": "disabled"}
    assert "thinking" not in payloads[1]

    consume(client)  # 第二次请求：已经记住这家不认这个字段
    assert "thinking" not in sent_payloads(calls)[2]


def test_anthropic_never_gets_the_thinking_field():
    calls: list[dict[str, Any]] = []
    consume(make(fixture_transport(ANTHROPIC_STREAM, calls), profile=ANTHROPIC_COMPATIBLE))
    assert "thinking" not in sent_payloads(calls)[0]
