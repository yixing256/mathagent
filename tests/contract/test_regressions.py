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


# ---- 2026-12-03 自查新发现（六条）----


def test_clean_eof_without_done_is_an_error_not_a_complete_answer() -> None:
    """连接被网关正常关掉、却没有 [DONE]/finish_reason：半句话不能算答完。"""
    from mathagent.ai.client import LLMClient
    from mathagent.services.explain_result import ExplainService

    from tests.contract.helpers import transport_returning
    from tests.contract.test_edge_cases import FAKE_ENV, profile_with_model

    body = 'data: {"choices":[{"delta":{"content":"甲可以再做"}}]}\n\n'
    calls: list[dict] = []
    transport = transport_returning(body, calls=calls)
    svc = ExplainService(LLMClient(profile_with_model(), transport, FAKE_ENV))
    run = {"run_id": "run-1", "status": "optimal", "objective_text": "最大化利润"}
    outcome = svc.explain(run)
    assert outcome.status == "error", "断流必须是 error，不能显示成 ok"
    assert outcome.code == LLMErrorCode.NETWORK.value
    assert outcome.text == "甲可以再做", "已经收到的文字要保留"
    assert "还没说完" in outcome.user_message
    assert len(calls) == 1, "已经吐过正文，不该重试"


def test_anthropic_stream_without_message_stop_is_an_error() -> None:
    lines = [
        "event: message_start",
        'data: {"message":{"usage":{"input_tokens":5,"output_tokens":0}}}',
        "",
        "event: content_block_delta",
        'data: {"delta":{"type":"text_delta","text":"半句"}}',
        "",
    ]
    with pytest.raises(LLMError) as info:
        list(anthropic_stream(lines))
    assert info.value.code is LLMErrorCode.PROTOCOL
    assert info.value.retryable is False


def test_endpoint_is_not_doubled_when_user_pastes_full_url() -> None:
    from mathagent.ai.client import _endpoint

    assert _endpoint(OPENAI_COMPATIBLE, "https://api.x.com/v1") == (
        "https://api.x.com/v1/chat/completions"
    )
    assert _endpoint(OPENAI_COMPATIBLE, "https://api.x.com/v1/chat/completions") == (
        "https://api.x.com/v1/chat/completions"
    )
    assert _endpoint(ANTHROPIC_COMPATIBLE, "https://api.y.com/v1/messages") == (
        "https://api.y.com/v1/messages"
    )


def test_model_prefix_does_not_claim_a_longer_sibling() -> None:
    from mathagent.ai.profiles import capabilities_for, verified_model

    assert verified_model(OPENAI_COMPATIBLE, "deepseek-flash") == "deepseek-flash"
    assert verified_model(OPENAI_COMPATIBLE, "deepseek-flash-0901") == "deepseek-flash"
    assert verified_model(OPENAI_COMPATIBLE, "deepseek-flashlite") is None
    caps = capabilities_for(OPENAI_COMPATIBLE, "deepseek-flashlite")
    assert caps is OPENAI_COMPATIBLE.capabilities, "没实测过的兄弟型号要回落保守默认"


def test_env_file_accepts_export_prefix_and_inline_comment(tmp_path) -> None:
    from mathagent.ai.client import load_env_file

    env_file = tmp_path / ".env"
    env_file.write_text(
        "export MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE=deepseek-flash\n"
        "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE=sk-abc   # 这是注释\n"
        'MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE="https://a.invalid"  # 带引号\n',
        encoding="utf-8",
    )
    values = load_env_file(env_file)
    assert values["MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE"] == "deepseek-flash"
    assert values["MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE"] == "sk-abc"
    assert values["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"] == "https://a.invalid"


def test_cancel_before_send_makes_no_request() -> None:
    from mathagent.ai.client import LLMClient

    from tests.contract.helpers import transport_returning
    from tests.contract.test_edge_cases import FAKE_ENV, profile_with_model

    calls: list[dict] = []
    client = LLMClient(profile_with_model(), transport_returning("", calls=calls), FAKE_ENV)
    request = LLMRequest(messages=(Message(role="user", text="hi"),))
    with pytest.raises(LLMError) as info:
        list(client.stream(request, should_stop=lambda: True))
    assert info.value.code is LLMErrorCode.CANCELED
    assert calls == [], "用户已经点了停止，就不该再发请求"
