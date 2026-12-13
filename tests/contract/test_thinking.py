"""按当前模型的实测能力发送思考开关，参数错误只报告一次。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import ChunkKind, LLMRequest, Message
from mathagent.ai.errors import LLMError, LLMErrorCode, UnsupportedCapability
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE, ProviderProfile
from mathagent.ai.transport import Transport

from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning

STREAM = "openai_stream.sse"
ANTHROPIC_STREAM = "anthropic_stream.sse"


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


def consume(client: LLMClient, model: str = "deepseek-flash") -> str:
    text = ""
    request = LLMRequest(messages=(Message("user", "hi"),), model=model)
    for chunk in client.stream(request):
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


def test_auto_checks_the_request_model_on_every_call():
    calls: list[dict[str, Any]] = []
    client = make(fixture_transport(STREAM, calls))
    consume(client, "deepseek-chat")
    consume(client, "deepseek-flash")
    unknown, verified = sent_payloads(calls)
    assert "thinking" not in unknown
    assert verified["thinking"] == {"type": "disabled"}


def test_explicit_thinking_requires_verified_support():
    calls: list[dict[str, Any]] = []
    env = {**FAKE_ENV, "MATHAGENT_LLM_THINKING": "on"}
    with pytest.raises(UnsupportedCapability) as error:
        consume(make(fixture_transport(STREAM, calls), env), "unverified")
    assert error.value.capability == "thinking"
    assert calls == []


@pytest.mark.parametrize("status", [400, 422])
def test_invalid_request_is_reported_without_resending(status: int):
    calls: list[dict[str, Any]] = []
    body = json.dumps({"error": {"message": "Unrecognized request argument: thinking"}})
    client = make(transport_returning(body, status, "application/json", calls))
    with pytest.raises(LLMError) as error:
        consume(client)
    assert error.value.code is LLMErrorCode.INVALID_REQUEST
    assert len(calls) == 1


def test_anthropic_never_gets_the_thinking_field():
    calls: list[dict[str, Any]] = []
    consume(make(fixture_transport(ANTHROPIC_STREAM, calls), profile=ANTHROPIC_COMPATIBLE))
    assert "thinking" not in sent_payloads(calls)[0]
