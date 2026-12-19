"""ai/contracts.py — 双协议接入层的统一契约。

上游（services / app）只认这里的类型；两家厂商的事件名、字段名都不许漏出去。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Capability(str, Enum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class ChunkKind(str, Enum):
    THINKING_DELTA = "thinking_delta"
    TEXT_DELTA = "text_delta"
    TOOL_DELTA = "tool_delta"
    USAGE = "usage"
    DONE = "done"


class FinishReason(str, Enum):
    STOP = "stop"
    LENGTH = "length"
    TOOL_CALLS = "tool_calls"
    CONTENT_FILTER = "content_filter"
    ERROR = "error"


@dataclass(frozen=True)
class Attachment:
    """图片附件：只允许 data_url 或 https url 两种形状。"""

    mime: str
    data_url: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Message:
    role: str  # user / assistant / system
    text: str = ""
    attachments: tuple[Attachment, ...] = ()
    calls: tuple[Call, ...] = ()
    reply_to: str = ""


def check_tools(messages: tuple[Message, ...]) -> None:
    pending: set[str] = set()
    seen: set[str] = set()
    for message in messages:
        if message.role == "tool" or message.reply_to:
            if message.role != "tool" or message.reply_to not in pending or message.calls:
                raise ValueError("工具响应编号不匹配")
            pending.remove(message.reply_to)
            continue
        if pending:
            raise ValueError("工具响应不完整")
        for call in message.calls:
            if not call.id or call.id in seen or not call.name or message.role != "assistant":
                raise ValueError("重复或非法工具编号")
            pending.add(call.id)
            seen.add(call.id)
    if pending:
        raise ValueError("缺少工具响应")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str = ""
    parameters: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None

    @classmethod
    def from_raw(cls, input_tokens: object, output_tokens: object) -> Usage:
        def count(raw: object) -> int | None:
            return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None

        input_count, output_count = count(input_tokens), count(output_tokens)
        total = None
        if input_count is not None and output_count is not None:
            total = input_count + output_count
        return cls(input_count, output_count, total)

    def merged(self, other: Usage) -> Usage:
        """两种协议都是分段报用量（先 input，后 output），这里取后到者优先。"""
        return Usage.from_raw(
            other.input_tokens if other.input_tokens is not None else self.input_tokens,
            other.output_tokens if other.output_tokens is not None else self.output_tokens,
        )


@dataclass(frozen=True)
class LLMRequest:
    """一次调用要的全部信息。业务 Prompt 在 services 层拼好再交进来。"""

    messages: tuple[Message, ...]
    system: str = ""
    max_tokens: int | None = None
    temperature: float | None = None
    stop: tuple[str, ...] = ()
    tools: tuple[ToolSpec, ...] = ()
    response_format: Mapping[str, Any] | None = None
    model: str = ""
    stream: bool = True
    timeout_s: float = 120.0
    metadata: Mapping[str, Any] = field(default_factory=dict)
    prefer_thinking: bool = False

    @property
    def run_id(self) -> str:
        return str(self.metadata.get("run_id", ""))


@dataclass(frozen=True)
class LLMChunk:
    kind: ChunkKind
    text: str = ""
    tool_call: Mapping[str, Any] | None = None
    usage: Usage | None = None
    finish_reason: FinishReason | None = None


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[Mapping[str, Any]] = field(default_factory=list)
    finish_reason: FinishReason = FinishReason.STOP
    usage: Usage = field(default_factory=Usage)
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    raw_status: int = 200
