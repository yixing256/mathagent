"""回归：第二轮深读发现的问题，每条一个用例钉住。"""

from __future__ import annotations

import dataclasses

import pytest
from mathagent.ai.anthropic_adapter import build_payload as anthropic_payload
from mathagent.ai.anthropic_adapter import parse_stream as anthropic_stream
from mathagent.ai.capability import Capabilities
from mathagent.ai.contracts import (
    Attachment,
    Capability,
    ChunkKind,
    FinishReason,
    LLMRequest,
    Message,
)
from mathagent.ai.errors import LLMError, LLMErrorCode, from_status
from mathagent.ai.openai_adapter import build_payload as openai_payload
from mathagent.ai.openai_adapter import parse_stream as openai_stream
from mathagent.ai.profiles import (
    ANTHROPIC_COMPATIBLE,
    OPENAI_COMPATIBLE,
    base_url_from_env,
)
from mathagent.ai.redact import redact_mapping


def req(**kwargs: object) -> LLMRequest:
    base: dict[str, object] = {"messages": (Message("user", "hi"),), "model": "m"}
    base.update(kwargs)
    return LLMRequest(**base)  # type: ignore[arg-type]


def test_anthropic_crlf_blank_lines_do_not_leak_event():
    lines = [
        "event: message_start\r",
        'data: {"message":{"usage":{"input_tokens":5}}}\r',
        "\r",
        "event: content_block_delta\r",
        'data: {"delta":{"type":"text_delta","text":"好"}}\r',
        "\r",
        "event: message_stop\r",
        'data: {"type":"message_stop"}\r',
        "\r",
    ]
    chunks = list(anthropic_stream(lines))
    assert [c.kind for c in chunks] == [
        ChunkKind.USAGE,
        ChunkKind.TEXT_DELTA,
        ChunkKind.DONE,
    ]


def test_anthropic_reports_exactly_one_done():
    lines = [
        "event: message_delta",
        'data: {"delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":9}}',
        "",
        "event: message_stop",
        'data: {"type":"message_stop"}',
        "",
    ]
    done = [c for c in anthropic_stream(lines) if c.kind is ChunkKind.DONE]
    assert len(done) == 1
    assert done[0].finish_reason is FinishReason.STOP


def test_anthropic_overloaded_is_retryable():
    lines = [
        "event: error",
        'data: {"error":{"type":"overloaded_error","message":"busy"}}',
        "",
    ]
    with pytest.raises(LLMError) as info:
        list(anthropic_stream(lines))
    assert info.value.retryable, "服务过载是临时故障，应当允许重试"


def test_openai_invalid_request_error_keeps_its_code():
    lines = ['data: {"error":{"type":"invalid_request_error","message":"bad model"}}']
    with pytest.raises(LLMError) as info:
        list(openai_stream(lines))
    assert info.value.code is LLMErrorCode.INVALID_REQUEST


def test_openai_insufficient_quota_is_auth():
    lines = ['data: {"error":{"code":"insufficient_quota","message":"no money"}}']
    with pytest.raises(LLMError) as info:
        list(openai_stream(lines))
    assert info.value.code is LLMErrorCode.AUTH
    assert not info.value.retryable


def test_5xx_is_retryable_even_if_body_mentions_context_or_safety():
    error = from_status(500, '{"error":"context_length exceeded; safety check"}')
    assert error.code is LLMErrorCode.UNKNOWN
    assert error.retryable


def test_payment_required_is_not_reported_as_protocol_error():
    assert from_status(402, "no quota").code is LLMErrorCode.AUTH


def test_insecure_lookalike_host_is_rejected():
    env = {OPENAI_COMPATIBLE.base_url_env: "http://127.0.0.1.evil.com/v1"}
    with pytest.raises(LLMError):
        base_url_from_env(OPENAI_COMPATIBLE, env, allow_insecure_local=True)


def test_real_localhost_is_allowed_only_with_flag():
    env = {OPENAI_COMPATIBLE.base_url_env: "http://localhost:8080/v1/"}
    assert base_url_from_env(OPENAI_COMPATIBLE, env, allow_insecure_local=True) == (
        "http://localhost:8080/v1"
    )
    with pytest.raises(LLMError):
        base_url_from_env(OPENAI_COMPATIBLE, env)


def test_https_base_url_keeps_path_and_drops_trailing_slash():
    env = {OPENAI_COMPATIBLE.base_url_env: "https://api.example.com/v1/"}
    assert base_url_from_env(OPENAI_COMPATIBLE, env) == "https://api.example.com/v1"


def vision_profile(profile):
    caps = Capabilities(
        dict(profile.capabilities) | {"vision": Capability.SUPPORTED},
        profile=profile.name,
    )
    return dataclasses.replace(profile, capabilities=caps)


def test_anthropic_requires_data_url_for_images():
    profile = vision_profile(ANTHROPIC_COMPATIBLE)
    with pytest.raises(LLMError) as info:
        anthropic_payload(
            req(
                messages=(
                    Message(
                        "user",
                        "看图",
                        (Attachment(mime="image/png", url="https://x/y.png"),),
                    ),
                )
            ),
            profile,
        )
    assert info.value.code is LLMErrorCode.INVALID_REQUEST


def test_anthropic_uses_base64_source_for_real_attachments():
    profile = vision_profile(ANTHROPIC_COMPATIBLE)
    payload = anthropic_payload(
        req(
            messages=(
                Message(
                    "user",
                    "看图",
                    (Attachment(mime="image/png", data_url="QUJD"),),
                ),
            )
        ),
        profile,
    )
    block = payload["messages"][0]["content"][1]
    assert block["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": "QUJD",
    }


def test_empty_attachment_is_invalid_request():
    profile = vision_profile(OPENAI_COMPATIBLE)
    with pytest.raises(LLMError) as info:
        openai_payload(
            req(messages=(Message("user", "看图", (Attachment(mime="image/png"),)),)),
            profile,
        )
    assert info.value.code is LLMErrorCode.INVALID_REQUEST


def test_redact_walks_into_lists():
    data = {
        "messages": [{"role": "user", "authorization": "Bearer abcdefghijklmn"}],
        "tags": ["sk-FAKE-not-a-real-key"],
    }
    cleaned = redact_mapping(data)
    assert cleaned["messages"][0]["authorization"] == "****"
    assert "1234567890abcdef" not in cleaned["tags"][0]
