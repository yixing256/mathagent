"""ai/anthropic_adapter.py — Anthropic 兼容协议。

与 OpenAI 的差别都在这里消化：system 是独立字段、max_tokens 必填、
stop 叫 stop_sequences、流式是命名事件（content_block_delta 等）。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from .contracts import ChunkKind, FinishReason, LLMChunk, LLMRequest, Message, Usage, check_tools
from .errors import LLMError, LLMErrorCode
from .profiles import ProviderProfile, capabilities_for

_STOP_REASON = {
    "end_turn": FinishReason.STOP,
    "stop_sequence": FinishReason.STOP,
    "max_tokens": FinishReason.LENGTH,
    "tool_use": FinishReason.TOOL_CALLS,
    "refusal": FinishReason.CONTENT_FILTER,
}


def _content_of(message: Message) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    if message.text:
        blocks.append({"type": "text", "text": message.text})
    for att in message.attachments:
        # Anthropic 的 image source 只接受 base64；URL 形式发过去必被 400。
        if not att.data_url:
            raise LLMError(
                LLMErrorCode.INVALID_REQUEST,
                "anthropic image attachment requires data_url",
                user_message="这个服务只接受内嵌图片，请重新选择图片。",
            )
        blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": att.mime,
                    "data": att.data_url,
                },
            }
        )
    if message.reply_to:
        return [{"type": "tool_result", "tool_use_id": message.reply_to, "content": message.text}]
    blocks.extend(
        {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
        for c in message.calls
    )
    return blocks


def build_payload(
    request: LLMRequest,
    profile: ProviderProfile,
    stream: bool = True,
    extra: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    check_tools(request.messages)
    model = (request.model or profile.default_model).strip()
    caps = capabilities_for(profile, model)
    # Anthropic 必填 max_tokens；默认值只从档案里取，不在这里写死数字。
    max_tokens = request.max_tokens or int(profile.defaults["max_tokens"])
    messages: list[dict[str, Any]] = []
    last_tool = False
    for m in request.messages:
        if m.reply_to and last_tool:
            messages[-1]["content"].extend(_content_of(m))
        else:
            messages.append({"role": "user" if m.reply_to else m.role, "content": _content_of(m)})
        last_tool = bool(m.reply_to)
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": messages,
        "stream": stream,
    }
    if request.system:
        payload["system"] = request.system
    if request.temperature is not None:
        payload["temperature"] = request.temperature
    if request.stop and caps.supports("stop"):
        payload["stop_sequences"] = list(request.stop)
    if request.tools and caps.supports("tools"):
        payload["tools"] = [
            {"name": tool.name, "description": tool.description, "input_schema": tool.parameters}
            for tool in request.tools
        ]
    if extra:
        payload.update(dict(extra))
    return payload


def _error_of(kind: str, error: Mapping[str, Any]) -> LLMError:
    text = json.dumps(error, ensure_ascii=False)[:500]
    if kind in ("authentication_error", "permission_error"):
        return LLMError(LLMErrorCode.AUTH, text)
    if kind == "rate_limit_error":
        return LLMError(LLMErrorCode.RATE_LIMIT, text)
    if kind == "invalid_request_error":
        if "too long" in text or "max_tokens" in text:
            return LLMError(LLMErrorCode.CONTEXT_LENGTH, text)
        return LLMError(LLMErrorCode.INVALID_REQUEST, text)
    if kind in ("overloaded_error", "api_error"):
        # 服务过载属于临时故障：给 client 的重试逻辑一次机会，别直接判死
        return LLMError(LLMErrorCode.UNKNOWN, text, retry=True)
    return LLMError(LLMErrorCode.PROTOCOL, text)


def _object_field(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise LLMError(LLMErrorCode.PROTOCOL, f"invalid object field: {key}")
    return value


def parse_stream(lines: Iterable[str]) -> Iterator[LLMChunk]:
    """命名事件 + data 行成对出现；空行是事件结束。"""
    event = ""
    finished = False
    tool_indices: dict[int, int] = {}
    for line in lines:
        line = line.rstrip("\r")
        if not line.strip():
            event = ""
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LLMError(LLMErrorCode.PROTOCOL, f"bad SSE payload: {raw[:200]}") from exc
        # 事件数据必须是对象：null/数组都是对面不按协议发，别在半路 AttributeError。
        if not isinstance(data, Mapping):
            raise LLMError(LLMErrorCode.PROTOCOL, f"unexpected SSE payload: {raw[:200]}")

        if event == "content_block_start":
            block = _object_field(data, "content_block")
            if block.get("type") == "tool_use":
                index = data.get("index")
                if type(index) is not int or index < 0 or index in tool_indices:
                    raise LLMError(LLMErrorCode.PROTOCOL, "invalid tool block index")
                # Content indices also count preceding text or thinking blocks.
                tool_indices[index] = len(tool_indices)
                yield LLMChunk(
                    ChunkKind.TOOL_DELTA,
                    tool_call={
                        "index": tool_indices[index],
                        "id": block.get("id"),
                        "name": block.get("name"),
                    },
                )
        elif event == "message_start":
            usage = _object_field(_object_field(data, "message"), "usage")
            yield LLMChunk(
                ChunkKind.USAGE,
                usage=Usage.from_raw(usage.get("input_tokens"), usage.get("output_tokens")),
            )
        elif event == "content_block_delta":
            delta = _object_field(data, "delta")
            if (
                delta.get("type") == "text_delta"
                and isinstance(delta.get("text"), str)
                and delta["text"]
            ):
                yield LLMChunk(ChunkKind.TEXT_DELTA, text=delta["text"])
            elif delta.get("type") == "thinking_delta":
                thinking = delta.get("thinking")
                if isinstance(thinking, str) and thinking:
                    yield LLMChunk(ChunkKind.THINKING_DELTA, text=thinking)
            elif delta.get("type") == "input_json_delta":
                index = data.get("index")
                if type(index) is not int or index not in tool_indices:
                    raise LLMError(LLMErrorCode.PROTOCOL, "tool delta without matching block")
                yield LLMChunk(
                    ChunkKind.TOOL_DELTA,
                    tool_call={
                        "index": tool_indices[index],
                        "arguments": delta.get("partial_json", ""),
                    },
                )
        elif event == "message_delta":
            usage = _object_field(data, "usage")
            if usage.get("output_tokens") is not None:
                yield LLMChunk(ChunkKind.USAGE, usage=Usage.from_raw(None, usage["output_tokens"]))
            reason = _object_field(data, "delta").get("stop_reason")
            if reason and not finished:
                finished = True
                yield LLMChunk(
                    ChunkKind.DONE,
                    finish_reason=_STOP_REASON.get(reason, FinishReason.ERROR),
                )
        elif event == "message_stop" and not finished:
            finished = True
            yield LLMChunk(ChunkKind.DONE)
        elif event == "error":
            error = _object_field(data, "error")
            raise _error_of(str(error.get("type", "")), error)
    if not finished:
        # 连接在 message_stop 之前就断了：半句话不能当完整答案。
        raise LLMError(
            LLMErrorCode.PROTOCOL,
            "anthropic stream ended before message_stop",
            user_message="回答还没说完就断了，已经收到的部分保留在上面。可以再点一次。",
            retry=False,
        )
