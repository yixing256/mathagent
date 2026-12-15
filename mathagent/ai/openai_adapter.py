"""ai/openai_adapter.py — OpenAI 兼容协议的字段翻译与流式解析。

只做两件事：把 LLMRequest 翻成对方要的 JSON；把对方的事件翻成 LLMChunk。
业务 Prompt、能力判断、重试都不在这里。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from .contracts import (
    ChunkKind,
    FinishReason,
    LLMChunk,
    LLMRequest,
    Message,
    ToolSpec,
    Usage,
    check_tools,
)
from .errors import LLMError, LLMErrorCode
from .profiles import ProviderProfile, capabilities_for

_FINISH = {
    "stop": FinishReason.STOP,
    "length": FinishReason.LENGTH,
    "tool_calls": FinishReason.TOOL_CALLS,
    "function_call": FinishReason.TOOL_CALLS,
    "content_filter": FinishReason.CONTENT_FILTER,
}


def _content_of(message: Message) -> Any:
    if not message.attachments:
        return message.text
    parts: list[dict[str, Any]] = [{"type": "text", "text": message.text}]
    for att in message.attachments:
        image = att.data_url or att.url
        if not image:
            raise LLMError(
                LLMErrorCode.INVALID_REQUEST,
                "attachment without data_url or url",
                user_message="这张图片没有读到内容，请重新选择。",
            )
        parts.append({"type": "image_url", "image_url": {"url": image}})
    return parts


def _tool_payload(tools: Iterable[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": dict(t.parameters),
            },
        }
        for t in tools
    ]


def build_payload(
    request: LLMRequest,
    profile: ProviderProfile,
    stream: bool = True,
    extra: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    check_tools(request.messages)
    model = (request.model or profile.default_model).strip()
    caps = capabilities_for(profile, model)
    messages: list[dict[str, Any]] = []
    if request.system:
        messages.append({"role": "system", "content": request.system})
    for message in request.messages:
        entry = {"role": message.role, "content": _content_of(message)}
        if message.calls:
            entry["tool_calls"] = [
                {
                    "type": "function",
                    "id": call.id,
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(
                            call.arguments, ensure_ascii=False, allow_nan=False
                        ),
                    },
                }
                for call in message.calls
            ]
        if message.reply_to:
            entry["tool_call_id"] = message.reply_to
        messages.append(entry)

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": stream,
    }
    if request.max_tokens is not None and caps.of("max_tokens").value != "unsupported":
        payload["max_tokens"] = request.max_tokens
    if request.temperature is not None:
        payload["temperature"] = request.temperature
    if request.stop and caps.supports("stop"):
        payload["stop"] = list(request.stop)
    if request.tools and caps.supports("tools"):
        payload["tools"] = _tool_payload(request.tools)
    if request.response_format is not None and caps.supports("json_mode"):
        payload["response_format"] = dict(request.response_format)
    if stream and caps.supports("usage"):
        payload["stream_options"] = {"include_usage": True}
    # 服务商私有字段（比如关掉推理模型的思考）：只在上层明确要求时才加，
    # 默认什么都不带，免得把别的服务写成 400。
    if extra:
        payload.update(dict(extra))
    return payload


def parse_line(line: str) -> list[LLMChunk]:
    """一行 SSE → 0..n 个 LLMChunk。不认识的行直接跳过，不猜。"""
    if not line.startswith("data:"):
        return []
    raw = line[5:].strip().rstrip("\r")
    if not raw:
        return []
    if raw == "[DONE]":
        return [LLMChunk(ChunkKind.DONE, finish_reason=FinishReason.STOP)]

    try:
        event = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMError(LLMErrorCode.PROTOCOL, f"bad SSE payload: {raw[:200]}") from exc

    # 外部输入只信形状：网关发 `null` 当心跳就跳过，
    # 发数组/字符串/数字说明对面根本不是这个协议，直接报错。
    if event is None:
        return []
    if not isinstance(event, Mapping):
        raise LLMError(LLMErrorCode.PROTOCOL, f"unexpected SSE payload: {raw[:200]}")

    error = event.get("error")
    if error is not None:
        # 有些网关会发 `"error": null` 当心跳：那不是错误帧，别把它当字典用。
        if isinstance(error, Mapping):
            raise _error_of(error)
        raise LLMError(LLMErrorCode.PROTOCOL, f"bad error frame: {str(error)[:200]}")

    chunks: list[LLMChunk] = []
    usage = event.get("usage")
    if isinstance(usage, Mapping) and usage:
        chunks.append(
            LLMChunk(
                ChunkKind.USAGE,
                usage=Usage.from_raw(usage.get("prompt_tokens"), usage.get("completion_tokens")),
            )
        )

    choices = event.get("choices")
    if not isinstance(choices, list):
        choices = []
    for choice in choices:
        if not isinstance(choice, Mapping):
            continue
        delta = choice.get("delta")
        if not isinstance(delta, Mapping):
            delta = {}
        thinking = delta.get("reasoning_content")
        if isinstance(thinking, str) and thinking:
            chunks.append(LLMChunk(ChunkKind.THINKING_DELTA, text=thinking))
        text = delta.get("content")
        if isinstance(text, str) and text:
            chunks.append(LLMChunk(ChunkKind.TEXT_DELTA, text=text))
        calls = delta.get("tool_calls")
        if isinstance(calls, list):
            for call in calls:
                if isinstance(call, Mapping):
                    chunks.append(LLMChunk(ChunkKind.TOOL_DELTA, tool_call=call))
        reason = choice.get("finish_reason")
        if reason:
            chunks.append(
                LLMChunk(
                    ChunkKind.DONE,
                    finish_reason=_FINISH.get(reason, FinishReason.ERROR),
                )
            )
    return chunks


def _error_of(error: Mapping[str, Any]) -> LLMError:
    text = json.dumps(error, ensure_ascii=False)[:500]
    kind = str(error.get("type") or "") + " " + str(error.get("code") or "")
    if "insufficient_quota" in kind:
        return LLMError(
            LLMErrorCode.AUTH,
            text,
            user_message="账户额度不足，请先充值或更换密钥。",
        )
    if "invalid_request" in kind:
        return LLMError(LLMErrorCode.INVALID_REQUEST, text)
    if "rate" in kind:
        return LLMError(LLMErrorCode.RATE_LIMIT, text)
    if "auth" in kind or "key" in kind:
        return LLMError(LLMErrorCode.AUTH, text)
    if "context" in kind or "length" in kind:
        return LLMError(LLMErrorCode.CONTEXT_LENGTH, text)
    if "content" in kind or "policy" in kind:
        return LLMError(LLMErrorCode.CONTENT_FILTER, text)
    return LLMError(LLMErrorCode.PROTOCOL, text)


def parse_stream(lines: Iterable[str]) -> Iterator[LLMChunk]:
    """整条流只补一个 DONE：已有 finish_reason 时不再重复报。

    **收尾必须看得见**：连接被网关掐断、模型还没说完就 EOF 时，
    这里要抛错而不是安静结束——否则半句话会被当成完整答案显示给用户。
    """
    finished = False
    for line in lines:
        for chunk in parse_line(line):
            if chunk.kind is ChunkKind.DONE:
                if finished:
                    continue
                finished = True
            yield chunk
    if not finished:
        raise LLMError(
            LLMErrorCode.NETWORK,
            "stream ended without finish_reason or [DONE]",
            user_message="回答还没说完就断了，已经收到的部分保留在上面。可以再点一次。",
            retry=False,
        )
