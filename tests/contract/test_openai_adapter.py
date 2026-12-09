import dataclasses
import json

import pytest
from mathagent.ai import openai_adapter
from mathagent.ai.capability import Capabilities
from mathagent.ai.contracts import (
    Attachment,
    Capability,
    ChunkKind,
    FinishReason,
    LLMRequest,
    Message,
    ToolSpec,
)
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import OPENAI_COMPATIBLE

from tests.contract.helpers import read_fixture


def request(tools: bool = False, model: str = "deepseek-flash") -> LLMRequest:
    return LLMRequest(
        messages=(Message("user", "甲 2 批，乙 2 批，目标值 10 万元"),),
        system="你是解释员",
        max_tokens=600,
        temperature=0.2,
        stop=("END",),
        tools=(ToolSpec("lookup", "查表"),) if tools else (),
        model=model,
        stream=True,
        metadata={"run_id": "run-4"},
    )


def test_payload_puts_system_first_and_keeps_token_name():
    payload = openai_adapter.build_payload(request(), OPENAI_COMPATIBLE)
    assert payload["messages"][0] == {"role": "system", "content": "你是解释员"}
    assert payload["messages"][1]["role"] == "user"
    assert "甲 2 批" in payload["messages"][1]["content"]
    assert payload["max_tokens"] == 600
    assert "max_completion_tokens" not in payload
    assert payload["stop"] == ["END"]
    assert payload["stream"] is True
    assert payload["stream_options"] == {"include_usage": True}


def test_tools_are_sent_when_matrix_says_supported():
    payload = openai_adapter.build_payload(request(tools=True), OPENAI_COMPATIBLE)
    assert payload["tools"][0]["function"]["name"] == "lookup"


def test_tools_are_not_sent_when_matrix_says_unknown():
    unknown = dataclasses.replace(
        OPENAI_COMPATIBLE,
        capabilities=Capabilities(
            {**dict(OPENAI_COMPATIBLE.capabilities), "tools": Capability.UNKNOWN},
            profile="test-unknown-tools",
        ),
    )
    # 用没实测过的模型名，才会落到 profile.capabilities 这一层
    payload = openai_adapter.build_payload(request(tools=True, model="domestic-model"), unknown)
    assert "tools" not in payload


def test_stream_reassembles_recorded_text():
    chunks = list(openai_adapter.parse_stream(read_fixture("openai_stream.sse").splitlines()))
    text = "".join(c.text for c in chunks if c.kind is ChunkKind.TEXT_DELTA)
    assert text == "甲可以再做 1 批，因为机时还剩 1。"
    assert [c.kind for c in chunks if c.kind is ChunkKind.DONE] == [ChunkKind.DONE]


def test_usage_and_finish_reason_are_normalised():
    chunks = list(openai_adapter.parse_stream(read_fixture("openai_stream.sse").splitlines()))
    usage = next(c for c in chunks if c.kind is ChunkKind.USAGE).usage
    assert usage.input_tokens == 48
    assert usage.output_tokens == 21
    assert usage.total_tokens == 69
    reasons = [c.finish_reason for c in chunks if c.finish_reason is not None]
    assert reasons == [FinishReason.STOP]


def test_error_payload_becomes_llm_error():
    payload = json.dumps(json.loads(read_fixture("openai_429.json")))
    with pytest.raises(LLMError) as info:
        openai_adapter.parse_line("data: " + payload)
    assert info.value.code is LLMErrorCode.RATE_LIMIT
    assert info.value.retryable


def test_unknown_event_lines_are_skipped_not_guessed():
    assert openai_adapter.parse_line(": keep-alive") == []
    assert openai_adapter.parse_line("data:") == []


def test_image_attachment_becomes_image_url_part():
    """2026-12-01 实测 deepseek-flash 认 data URL 图片：附件必须发成 image_url 结构。"""
    request_with_image = dataclasses.replace(
        request(),
        messages=(
            Message(
                "user",
                "这张图里是什么颜色",
                attachments=(Attachment("image/png", data_url="data:image/png;base64,AAAA"),),
            ),
        ),
    )
    payload = openai_adapter.build_payload(request_with_image, OPENAI_COMPATIBLE)
    parts = payload["messages"][-1]["content"]
    assert parts[0] == {"type": "text", "text": "这张图里是什么颜色"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_text_only_message_stays_a_plain_string():
    payload = openai_adapter.build_payload(request(), OPENAI_COMPATIBLE)
    assert isinstance(payload["messages"][-1]["content"], str)
