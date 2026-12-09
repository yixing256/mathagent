"""补齐覆盖率：每一条都是「不测就会悄悄坏」的边界，不是为数字凑数。"""

from __future__ import annotations

import dataclasses
import json

import httpx
import pytest
from mathagent.ai import anthropic_adapter, openai_adapter
from mathagent.ai.capability import Capabilities
from mathagent.ai.client import LLMClient, open_client
from mathagent.ai.contracts import (
    Attachment,
    Capability,
    FinishReason,
    LLMRequest,
    Message,
    ToolSpec,
)
from mathagent.ai.errors import LLMError, LLMErrorCode, UnsupportedCapability
from mathagent.ai.profiles import (
    ANTHROPIC_COMPATIBLE,
    OPENAI_COMPATIBLE,
    ProfileRegistry,
    api_key_from_env,
    base_url_from_env,
)
from mathagent.ai.secure_store import (
    ChainStore,
    KeyringStore,
    backend_name,
)
from mathagent.ai.transport import Transport

from tests.contract.helpers import FAKE_ENV, read_fixture


def sse(*events: tuple[str, dict]) -> str:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)


# ---------------- 能力矩阵 ----------------


def test_unknown_dimension_name_is_a_programming_error():
    with pytest.raises(ValueError, match="unknown capability"):
        Capabilities({"turbo": Capability.SUPPORTED})


def test_require_all_stops_at_the_first_unsupported():
    caps = Capabilities({"stream": Capability.SUPPORTED, "tools": Capability.UNSUPPORTED})
    with pytest.raises(UnsupportedCapability) as info:
        caps.require_all(["stream", "tools"])
    assert info.value.capability == "tools"


# ---------------- 档案与地址 ----------------


def test_registry_rejects_unknown_profile_with_readable_message():
    registry = ProfileRegistry()
    assert registry.names() == ["openai-compatible", "anthropic-compatible"]
    assert len(registry.all()) == 2
    with pytest.raises(LLMError) as info:
        registry.get("nope")
    assert info.value.code is LLMErrorCode.INVALID_REQUEST
    assert "nope" in info.value.user_message


def test_missing_base_url_is_auth_not_crash():
    with pytest.raises(LLMError) as info:
        base_url_from_env(OPENAI_COMPATIBLE, {})
    assert info.value.code is LLMErrorCode.AUTH
    assert "服务地址" in info.value.user_message


def test_plain_http_is_rejected_even_for_lookalike_host():
    with pytest.raises(LLMError) as info:
        base_url_from_env(
            OPENAI_COMPATIBLE,
            {"MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "http://127.0.0.1.evil.com/v1"},
            allow_insecure_local=True,
        )
    assert info.value.code is LLMErrorCode.INVALID_REQUEST


def test_local_http_is_allowed_only_when_explicitly_opted_in():
    env = {"MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "http://127.0.0.1:11434/v1"}
    assert base_url_from_env(OPENAI_COMPATIBLE, env, allow_insecure_local=True) == (
        "http://127.0.0.1:11434/v1"
    )


def test_api_key_from_env_raises_when_blank():
    with pytest.raises(LLMError) as info:
        api_key_from_env(OPENAI_COMPATIBLE, {OPENAI_COMPATIBLE.api_key_env: "  "})
    assert info.value.code is LLMErrorCode.AUTH


# ---------------- OpenAI payload ----------------


def test_openai_payload_carries_temperature_tools_and_json_mode():
    request = LLMRequest(
        messages=(Message("user", "hi"),),
        model="m",
        temperature=0.2,
        tools=(ToolSpec("lookup", "查表", {"type": "object"}),),
        response_format={"type": "json_object"},
    )
    profile = dataclasses.replace(
        OPENAI_COMPATIBLE,
        capabilities=Capabilities(
            {
                "stream": Capability.SUPPORTED,
                "tools": Capability.SUPPORTED,
                "json_mode": Capability.SUPPORTED,
                "usage": Capability.SUPPORTED,
            }
        ),
    )
    payload = openai_adapter.build_payload(request, profile, stream=True)
    assert payload["temperature"] == 0.2
    assert payload["tools"][0]["function"]["name"] == "lookup"
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["stream_options"] == {"include_usage": True}


def test_openai_omits_max_tokens_when_profile_says_unsupported():
    profile = dataclasses.replace(
        OPENAI_COMPATIBLE,
        capabilities=Capabilities(
            {
                "stream": Capability.SUPPORTED,
                "max_tokens": Capability.UNSUPPORTED,
                "usage": Capability.SUPPORTED,
            }
        ),
    )
    payload = openai_adapter.build_payload(
        LLMRequest(messages=(Message("user", "hi"),), model="m", max_tokens=99),
        profile,
    )
    assert "max_tokens" not in payload


def test_openai_attachment_without_content_is_rejected():
    with pytest.raises(LLMError) as info:
        openai_adapter.build_payload(
            LLMRequest(
                messages=(Message("user", "看图", attachments=(Attachment("image/png"),)),),
                model="m",
            ),
            dataclasses.replace(
                OPENAI_COMPATIBLE,
                capabilities=Capabilities(
                    {"stream": Capability.SUPPORTED, "vision": Capability.SUPPORTED}
                ),
            ),
        )
    assert info.value.code is LLMErrorCode.INVALID_REQUEST
    assert "重新选择" in info.value.user_message


def test_openai_attachment_becomes_image_url_part():
    payload = openai_adapter.build_payload(
        LLMRequest(
            messages=(
                Message(
                    "user",
                    "这是什么",
                    attachments=(Attachment("image/png", data_url="data:image/png;base64,AAA"),),
                ),
            ),
            model="m",
        ),
        dataclasses.replace(
            OPENAI_COMPATIBLE,
            capabilities=Capabilities(
                {"stream": Capability.SUPPORTED, "vision": Capability.SUPPORTED}
            ),
        ),
    )
    content = payload["messages"][0]["content"]
    assert content[1]["image_url"]["url"].startswith("data:image/png")


def test_openai_tool_call_finish_reason_maps_to_tool_calls():
    chunks = openai_adapter.parse_line(
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1"}]},'
        '"finish_reason":"tool_calls"}]}'
    )
    kinds = [c.kind.value for c in chunks]
    assert kinds == ["tool_delta", "done"]
    assert chunks[1].finish_reason is FinishReason.TOOL_CALLS


@pytest.mark.parametrize(
    ("error", "code"),
    [
        ({"type": "insufficient_quota", "code": "insufficient_quota"}, LLMErrorCode.AUTH),
        ({"type": "invalid_request_error"}, LLMErrorCode.INVALID_REQUEST),
        ({"type": "rate_limit_exceeded"}, LLMErrorCode.RATE_LIMIT),
        ({"type": "authentication_error"}, LLMErrorCode.AUTH),
        ({"type": "context_length_exceeded"}, LLMErrorCode.CONTEXT_LENGTH),
        ({"type": "content_policy_violation"}, LLMErrorCode.CONTENT_FILTER),
        ({"type": "server_error"}, LLMErrorCode.PROTOCOL),
    ],
)
def test_openai_error_frame_maps_to_code(error, code):
    with pytest.raises(LLMError) as info:
        openai_adapter.parse_line("data: " + json.dumps({"error": error}))
    assert info.value.code is code


# ---------------- Anthropic ----------------


def test_anthropic_payload_carries_temperature():
    payload = anthropic_adapter.build_payload(
        LLMRequest(messages=(Message("user", "hi"),), model="m", temperature=0.7),
        ANTHROPIC_COMPATIBLE,
    )
    assert payload["temperature"] == 0.7


def test_anthropic_tool_use_start_and_argument_deltas():
    stream = sse(
        (
            "content_block_start",
            {"index": 0, "content_block": {"type": "tool_use", "name": "lookup"}},
        ),
        (
            "content_block_delta",
            {"index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"a":'}},
        ),
        (
            "content_block_delta",
            {"index": 0, "delta": {"type": "input_json_delta", "partial_json": "1}"}},
        ),
        ("message_stop", {}),
    )
    chunks = list(anthropic_adapter.parse_stream(stream.splitlines(keepends=True)))
    tools = [c.tool_call for c in chunks if c.kind.value == "tool_delta"]
    assert tools[0]["name"] == "lookup"
    assert tools[1]["arguments"] == '{"a":'
    assert chunks[-1].kind.value == "done"


@pytest.mark.parametrize(
    ("kind", "code", "retryable"),
    [
        ("authentication_error", LLMErrorCode.AUTH, False),
        ("permission_error", LLMErrorCode.AUTH, False),
        ("rate_limit_error", LLMErrorCode.RATE_LIMIT, True),
        ("invalid_request_error", LLMErrorCode.INVALID_REQUEST, False),
        ("overloaded_error", LLMErrorCode.UNKNOWN, True),
        ("api_error", LLMErrorCode.UNKNOWN, True),
        ("weird_error", LLMErrorCode.PROTOCOL, False),
    ],
)
def test_anthropic_error_event_maps_to_code(kind, code, retryable):
    stream = sse(("error", {"type": "error", "error": {"type": kind, "message": "x"}}))
    with pytest.raises(LLMError) as info:
        list(anthropic_adapter.parse_stream(stream.splitlines(keepends=True)))
    assert info.value.code is code
    assert info.value.retryable is retryable


def test_anthropic_context_overflow_inside_invalid_request():
    stream = sse(
        (
            "error",
            {
                "type": "error",
                "error": {"type": "invalid_request_error", "message": "prompt is too long"},
            },
        )
    )
    with pytest.raises(LLMError) as info:
        list(anthropic_adapter.parse_stream(stream.splitlines(keepends=True)))
    assert info.value.code is LLMErrorCode.CONTEXT_LENGTH


def test_anthropic_skips_noise_lines_and_blank_data():
    lines = ["hello\n", "data:   \n", "event: ping\n", "data: not-json\n"]
    with pytest.raises(LLMError) as info:
        list(anthropic_adapter.parse_stream(lines))
    assert info.value.code is LLMErrorCode.PROTOCOL


# ---------------- client 组合行为 ----------------


def test_tools_request_on_profile_without_tool_support_is_refused_before_send():
    transport = Transport(
        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="")))
    )
    no_tools = dataclasses.replace(
        OPENAI_COMPATIBLE,
        capabilities=Capabilities(
            {**dict(OPENAI_COMPATIBLE.capabilities), "tools": Capability.UNKNOWN},
            profile="test-unknown-tools",
        ),
    )
    client = LLMClient(no_tools, transport, FAKE_ENV)
    request = LLMRequest(
        messages=(Message("user", "hi"),),
        model="m",
        tools=(ToolSpec("lookup", "查表", {}),),
    )
    with pytest.raises(UnsupportedCapability) as info:
        list(client.stream(request))
    assert info.value.capability == "tools"


def test_response_format_on_anthropic_is_refused():
    client = LLMClient(
        ANTHROPIC_COMPATIBLE,
        Transport(client=httpx.Client()),
        FAKE_ENV,
    )
    with pytest.raises(UnsupportedCapability) as info:
        list(
            client.stream(
                LLMRequest(
                    messages=(Message("user", "hi"),),
                    model="m",
                    response_format={"type": "json_object"},
                )
            )
        )
    assert info.value.capability == "json_mode"


def test_complete_merges_fragmented_tool_calls():
    stream = (
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1",'
        '"function":{"name":"lookup","arguments":"{\\"a\\":"}}]}}]}\n'
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
        '"function":{"arguments":"1}"}}]}}]}\n'
        'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n'
        "data: [DONE]\n"
    )
    transport = Transport(
        client=httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, text=stream))
        )
    )
    client = LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV)
    response = client.complete(LLMRequest(messages=(Message("user", "hi"),), model="m"))
    assert response.tool_calls == [
        {"index": 0, "name": "lookup", "arguments": '{"a":1}', "id": "c1"}
    ]
    assert response.finish_reason is FinishReason.TOOL_CALLS


def test_tool_delta_without_index_is_kept_as_is():
    from mathagent.ai.client import _merge_tool_call

    merged = _merge_tool_call([], {"name": "loose"})
    assert merged == [{"name": "loose"}]


def test_open_client_uses_process_env(monkeypatch):
    monkeypatch.setenv(OPENAI_COMPATIBLE.api_key_env, "sk-from-process")
    monkeypatch.setenv(OPENAI_COMPATIBLE.base_url_env, "https://example.invalid/v1")
    client = open_client(OPENAI_COMPATIBLE, transport=Transport(client=httpx.Client()))
    assert client.resolve()[1] == "sk-from-process"


# ---------------- 存储层 ----------------


def test_keyring_set_failure_becomes_readable_error():
    class Broken:
        def set_password(self, service: str, account: str, secret: str) -> None:
            raise RuntimeError("拒绝访问")

        def get_password(self, service: str, account: str) -> str | None:
            return None

        def delete_password(self, service: str, account: str) -> None:
            return None

    store = KeyringStore(keyring_module=Broken())
    with pytest.raises(LLMError) as info:
        store.set("openai-compatible", "sk-x")
    assert info.value.code is LLMErrorCode.AUTH
    assert "保存凭据失败" in info.value.detail


def test_deleting_missing_entry_is_not_an_error():
    PasswordDeleteError = type("PasswordDeleteError", (Exception,), {})

    class Backend:
        def delete_password(self, service: str, account: str) -> None:
            raise PasswordDeleteError()

        def get_password(self, service: str, account: str) -> str | None:
            return None

        def set_password(self, service: str, account: str, secret: str) -> None:
            return None

    KeyringStore(keyring_module=Backend()).delete("anything")


def test_other_delete_failures_are_reported():
    class Backend:
        def delete_password(self, service: str, account: str) -> None:
            raise RuntimeError("后端坏了")

        def get_password(self, service: str, account: str) -> str | None:
            return None

        def set_password(self, service: str, account: str, secret: str) -> None:
            return None

    with pytest.raises(LLMError) as info:
        KeyringStore(keyring_module=Backend()).delete("anything")
    assert "删除凭据失败" in info.value.detail


def test_chain_delete_hits_last_store_only():
    from mathagent.ai.secure_store import MemoryStore

    first = MemoryStore({"x": "a"})
    second = MemoryStore({"x": "a"})
    ChainStore([first, second]).delete("x")
    assert first.get("x") == "a"
    assert second.get("x") is None


def test_backend_name_reports_unavailable_when_probe_raises():
    class Bad:
        def get_keyring(self) -> object:
            raise RuntimeError("no backend")

    assert backend_name(Bad()) == "unavailable"


def test_backend_name_uses_module_when_given():
    class Fake:
        def get_keyring(self) -> object:
            return type("FancyKeyring", (), {})()

    assert backend_name(Fake()) == "FancyKeyring"


# ---------------- 流式收尾的整体一致性 ----------------


def test_openai_stream_fixture_still_parses_with_coverage_helpers():
    client = LLMClient(
        OPENAI_COMPATIBLE,
        Transport(
            client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda r: httpx.Response(200, text=read_fixture("openai_stream.sse"))
                )
            )
        ),
        FAKE_ENV,
    )
    chunks = list(client.stream(LLMRequest(messages=(Message("user", "hi"),), model="m")))
    assert sum(1 for c in chunks if c.kind.value == "done") == 1
