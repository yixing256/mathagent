"""ai/client.py — 统一入口：选档案 → 选 adapter → 校验能力 → 发送 → 归一化。

上层只拿到 LLMResponse / LLMChunk；协议差异、重试、取消都在这一层以下。
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import anthropic_adapter, openai_adapter
from .capability import Capabilities
from .contracts import ChunkKind, FinishReason, LLMChunk, LLMRequest, LLMResponse, Usage
from .errors import LLMError, LLMErrorCode, UnsupportedCapability
from .profiles import ProviderProfile, base_url_from_env, capabilities_for
from .secure_store import SecretStore
from .transport import MAX_RETRIES, STREAM_IDLE_TIMEOUT, Transport, retry_delay

# 一条流最多允许跑多久（秒）。空闲超时防"卡住不动"，这一条防"慢慢磨"。
TOTAL_STREAM_BUDGET = 600.0

# 单次回答里工具调用的上限。服务端给的 index 是外部输入，
# 一个几亿的 index 会把下面的补位循环变成内存炸弹。
MAX_TOOL_CALLS = 64


def _positive_float(raw: str | None, default: float) -> float:
    """环境变量转正数；写错就当没写，不让一个手滑的配置把功能关死。"""
    if raw is None:
        return default
    try:
        value = float(raw.strip())
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) and value > 0 else default


def _headers(profile: ProviderProfile, api_key: str) -> dict[str, str]:
    if profile.protocol == "anthropic":
        return {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "accept": "text/event-stream",
        }
    return {
        "authorization": f"Bearer {api_key}",
        "content-type": "application/json",
        "accept": "text/event-stream",
    }


def _endpoint(profile: ProviderProfile, base_url: str) -> str:
    suffix = "/messages" if profile.protocol == "anthropic" else "/chat/completions"
    base = base_url.rstrip("/")
    # 用户把整个接口地址粘进来（设置页照抄文档时很常见）：不再拼第二遍，
    # 否则会变成 .../chat/completions/chat/completions，被服务端当成路径写错。
    if base.endswith(suffix):
        return base
    # Preserve the path conventions of previously saved generic connections.
    if profile.name.startswith("custom-") and not urlsplit(base).path:
        return base + "/v1" + suffix
    if profile.protocol == "anthropic" and base.endswith("/anthropic"):
        return base + "/v1/messages"
    return base + suffix


class LLMClient:
    def __init__(
        self,
        profile: ProviderProfile,
        transport: Transport,
        env: Mapping[str, str] | None = None,
        allow_insecure_local: bool = False,
        store: SecretStore | None = None,
        thinking: str | None = None,
    ):
        self.profile = profile
        self.transport = transport
        self._env = env or {}
        self._allow_local = allow_insecure_local
        self.store = store
        mode = thinking or self._env.get("MATHAGENT_LLM_THINKING") or "auto"
        self._thinking_mode = mode.lower()
        # 整条流的总预算：空闲超时只防"卡住不动"，防不了"每 299 秒吐一个字"。
        self._total_budget = _positive_float(
            self._env.get("MATHAGENT_LLM_TOTAL_TIMEOUT_S"), TOTAL_STREAM_BUDGET
        )

    # ---- 解析配置（缺 Key / 地址不是崩溃，而是可显示的错误）----
    def resolve(self) -> tuple[str, str]:
        base_url = base_url_from_env(self.profile, self._env, self._allow_local)
        api_key = self._resolve_key()
        return base_url, api_key

    def _resolve_key(self) -> str:
        """环境变量优先（可审计），其次用户保存进凭据管理器的那份。"""
        from_env = (self._env.get(self.profile.api_key_env) or "").strip()
        if from_env:
            return from_env
        if self.store is not None:
            saved = (self.store.get(self.profile.name) or "").strip()
            if saved:
                return saved
        raise LLMError(
            LLMErrorCode.AUTH,
            f"{self.profile.api_key_env} is empty",
            user_message="还没有配置密钥，请在设置里填写。",
        )

    def _capabilities_for(self, request: LLMRequest) -> Capabilities:
        if not request.model.strip():
            # 空模型名发出去，服务端只会回一段英文报错；在本地拦住更好解释。
            raise LLMError(
                LLMErrorCode.INVALID_REQUEST,
                "empty model",
                user_message="还没有选择模型，请在设置里填写。",
            )
        caps = capabilities_for(self.profile, request.model or self.profile.default_model)
        caps.require("stream")
        if any(m.attachments for m in request.messages) and not caps.supports("vision"):
            raise UnsupportedCapability("vision", self.profile.name)
        if request.tools:
            caps.require("tools")
        if request.response_format is not None:
            caps.require("json_mode")
        return caps

    # ---- 流式 ----
    def stream(
        self, request: LLMRequest, should_stop: Callable[[], bool] | None = None
    ) -> Iterator[LLMChunk]:
        if should_stop is not None and should_stop():
            # 用户已经点了停止：连请求都不要发，别白花一次调用。
            raise LLMError(LLMErrorCode.CANCELED, "stopped before sending the request")
        caps = self._capabilities_for(request)
        extra = self._thinking_extra(caps, request.prefer_thinking)
        base_url, api_key = self.resolve()
        url = _endpoint(self.profile, base_url)
        headers = _headers(self.profile, api_key)
        builder = anthropic_adapter if self.profile.protocol == "anthropic" else openai_adapter
        payload = builder.build_payload(request, self.profile, stream=True, extra=extra)

        attempt = 0
        started = time.monotonic()

        def check_budget() -> None:
            if time.monotonic() - started > self._total_budget:
                raise LLMError(
                    LLMErrorCode.NETWORK,
                    f"stream exceeded {self._total_budget:.0f}s budget",
                    user_message="这次回答太久还没结束，已经先停下了。可以再点一次，或者换一个更快的模型。",
                    retry=False,
                )

        def stopped_or_expired() -> bool:
            check_budget()
            return should_stop is not None and should_stop()

        while True:
            emitted = False
            try:
                lines = self.transport.stream_lines(
                    url,
                    headers,
                    payload,
                    timeout_s=max(request.timeout_s, STREAM_IDLE_TIMEOUT),
                    should_stop=stopped_or_expired,
                )
                for chunk in builder.parse_stream(lines):
                    emitted = True
                    check_budget()
                    yield chunk
                return
            except LLMError as exc:
                if emitted:
                    raise
                if not exc.retryable or attempt >= MAX_RETRIES:
                    raise
                if time.monotonic() - started > self._total_budget:
                    raise LLMError(
                        LLMErrorCode.NETWORK,
                        "retry budget exhausted",
                        user_message=(
                            "这次回答太久还没结束，已经先停下了。"
                            "可以再点一次，或者换一个更快的模型。"
                        ),
                        retry=False,
                    ) from exc
                delay = exc.retry_after if exc.retry_after is not None else retry_delay(attempt)
                self.transport.wait(delay, stopped_or_expired)
                attempt += 1

    def _thinking_extra(self, caps: Capabilities, prefer: bool = False) -> dict[str, Any] | None:
        """仅向声明支持该开关的 OpenAI 兼容模型发送私有字段。"""
        if self._thinking_mode == "never":
            return None
        if self._thinking_mode == "on":
            caps.require("thinking")
        if self.profile.protocol != "openai" or not caps.supports("thinking"):
            return None
        enabled = self._thinking_mode == "on" or (self._thinking_mode == "auto" and prefer)
        if not enabled and self.profile.name == "deepseek":
            return None
        return {"thinking": {"type": "enabled" if enabled else "disabled"}}

    # ---- 非流式（同一条链路，只是把整段当一个 text_delta）----
    def complete(
        self,
        request: LLMRequest,
        should_stop: Callable[[], bool] | None = None,
        *,
        on_thinking: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        started = time.monotonic()
        text: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        usage = Usage()
        finish = FinishReason.STOP
        for chunk in self.stream(request, should_stop):
            if chunk.kind is ChunkKind.TEXT_DELTA:
                text.append(chunk.text)
            elif chunk.kind is ChunkKind.THINKING_DELTA and on_thinking is not None:
                on_thinking(chunk.text)
            elif chunk.kind is ChunkKind.TOOL_DELTA and chunk.tool_call is not None:
                tool_calls = _merge_tool_call(tool_calls, chunk.tool_call)
            elif chunk.kind is ChunkKind.USAGE and chunk.usage is not None:
                usage = usage.merged(chunk.usage)
            elif chunk.kind is ChunkKind.DONE and chunk.finish_reason is not None:
                finish = chunk.finish_reason
        return LLMResponse(
            text="".join(text),
            tool_calls=list(tool_calls),
            finish_reason=finish,
            usage=usage,
            provider=self.profile.name,
            model=request.model or self.profile.default_model,
            latency_ms=int((time.monotonic() - started) * 1000),
            raw_status=200,
        )


def _merge_tool_call(acc: list[dict[str, Any]], delta: Mapping[str, Any]) -> list[dict[str, Any]]:
    """服务端把一次工具调用切成多个 delta（按 index 归并），这里合并成完整调用。

    两种形状都要认：Anthropic 把 name/arguments 放在顶层，OpenAI 放在 function 里。
    """
    index = delta.get("index")
    # 负数的 index 会写到已有调用的末尾（悄悄改坏上一条），过大的 index 会
    # 让补位循环吃掉几个 G 内存；这两种都当成"不认识"原样附加。
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < MAX_TOOL_CALLS:
        return [*acc, dict(delta)]
    while len(acc) <= index:
        acc.append({"index": len(acc), "name": "", "arguments": ""})
    slot = acc[index]
    function = delta.get("function")
    nested = function if isinstance(function, Mapping) else {}
    name = delta.get("name") or nested.get("name")
    arguments = delta.get("arguments") or nested.get("arguments")
    if name:
        slot["name"] = name
    if arguments:
        slot["arguments"] = str(slot.get("arguments", "")) + str(arguments)
    if delta.get("id"):
        slot["id"] = delta["id"]
    return acc


def load_env_file(path: Path | str | None = None) -> dict[str, str]:
    """读本机 `.env`（已 gitignore）：KEY=VALUE，# 开头是注释，值两端引号去掉。

    读不到文件就当空；格式坏的行直接跳过——这是用户手写的文件，
    不该因为多打了几个空格就整个程序起不来。

    还认两种常见手误：`export KEY=VALUE`（照抄 shell 教程）与行尾注释
    `KEY=abc  # 说明`。行尾注释只在引号外、且前面有空白时才算注释，
    免得把密钥里合法的 `#` 吃掉。
    """
    target = Path(path) if path is not None else Path(".env")
    values: dict[str, str] = {}
    try:
        text = target.read_text(encoding="utf-8-sig")  # 记事本存 UTF-8 会带 BOM
    except (OSError, UnicodeDecodeError):
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        if name.lower().startswith("export "):
            name = name[7:].strip()
        if not name:
            continue
        values[name] = _env_value(value)
    return values


def _env_value(raw: str) -> str:
    """去掉两端空白与引号；引号外的行尾注释也去掉。"""
    value = raw.strip()
    if value[:1] in {'"', "'"}:
        quote = value[0]
        end = value.find(quote, 1)
        if end > 0:
            return value[1:end]
        return value[1:]
    for marker in (" #", "\t#"):
        position = value.find(marker)
        if position >= 0:
            value = value[:position]
            break
    return value.strip()


def env_file_candidates(cwd: Path | str | None = None) -> list[Path]:
    """按优先级列出 `.env` 的候选位置（角色包 §4：用户级 `.env`）。

    顺序：显式指定的 `MATHAGENT_ENV_FILE` → 用户目录 `%APPDATA%\\mathagent\\.env`
    → 当前工作目录 `.env`。打包后从开始菜单启动时 cwd 往往是安装目录甚至
    System32，所以"用户级"这一档必须排在前面，否则用户写的 `.env` 永远读不到。
    """
    candidates: list[Path] = []
    explicit = os.environ.get("MATHAGENT_ENV_FILE", "").strip()
    if explicit:
        candidates.append(Path(explicit))
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        candidates.append(Path(appdata) / "mathagent" / ".env")
    candidates.append((Path(cwd) if cwd is not None else Path()) / ".env")
    return candidates


def default_env(cwd: Path | str | None = None) -> dict[str, str]:
    """进程环境为准，缺的字段用第一个存在的 `.env` 补（角色包 §4 的第二优先级）。

    用的是"命中即止"：找到第一个能读的文件就不再往后看，免得同一台机器上
    两个 `.env` 各写一半、用户自己也说不清哪来的值。
    """
    merged = dict(os.environ)
    for path in env_file_candidates(cwd):
        if not path.is_file():
            continue
        for name, value in load_env_file(path).items():
            merged.setdefault(name, value)
        break
    return merged


def open_client(
    profile: ProviderProfile,
    env: Mapping[str, str] | None = None,
    transport: Transport | None = None,
    store: SecretStore | None = None,
) -> LLMClient:
    """便捷构造；env 默认 = 进程环境 + 本机 `.env`（环境变量优先）。"""
    return LLMClient(
        profile,
        transport or Transport(),
        env if env is not None else default_env(),
        store=store,
    )
