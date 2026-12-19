"""Provider settings shared by model creation and run explanations."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from random import randrange
from urllib.parse import urlsplit

from mathagent.ai.client import LLMClient, default_env, open_client
from mathagent.ai.contracts import Call, FinishReason, LLMRequest, Message, ToolSpec
from mathagent.ai.errors import LLMError
from mathagent.ai.profiles import (
    WORKBENCH_PROFILES,
    ProfileRegistry,
    ProviderProfile,
    workbench_profile,
)
from mathagent.ai.secure_store import KeyringStore, SecretStore
from mathagent.services.resources import resource_path

_REGISTRY = ProfileRegistry(WORKBENCH_PROFILES)
PRESETS = {"deepseek": "DeepSeek", "qwen": "通义千问"}
LEGACY = {
    "openai-compatible": "自定义 · OpenAI",
    "anthropic-compatible": "自定义 · Anthropic",
}
PROTOCOLS = {"openai": "OpenAI", "anthropic": "Anthropic"}


def _preset_address(name: str) -> str:
    """Only prefill the settings form. A request still needs an explicitly selected address."""
    if getattr(sys, "frozen", False):
        catalog = resource_path("provider-presets.json")
    else:
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return ""
        catalog = Path(local) / "MathAgent" / "official" / "provider-presets.json"
    try:
        data = json.loads(catalog.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as error:
        raise ValueError("无法读取供应商预设，请手动填写服务地址") from error
    address = data.get(name) if isinstance(data, dict) else None
    if not isinstance(address, str):
        return ""
    _check_address(address)
    return address.rstrip("/")


def legacy_connections() -> list[str]:
    env = default_env()
    return [name for name in LEGACY if env.get(_REGISTRY.get(name).base_url_env)]


@dataclass(frozen=True)
class Connection:
    name: str
    address: str = ""
    model: str = ""
    title: str = ""
    custom_protocol: str = ""
    tool_checks: tuple[str, ...] = ()

    @property
    def profile(self) -> ProviderProfile:
        if self.custom_protocol:
            profile = workbench_profile(self.name, self.custom_protocol)
        else:
            profile = _REGISTRY.get(self.name)
        if self.tool_check_id in self.tool_checks:
            return replace(profile, tested_tools=self.model)
        return profile

    @property
    def tool_check_id(self) -> str:
        # Bind a successful probe to one exact endpoint, protocol and model.
        return sha256(json.dumps([self.account, self.model]).encode()).hexdigest()

    @property
    def group(self) -> str:
        return self.name.removesuffix("-anthropic")

    @property
    def label(self) -> str:
        return self.title or PRESETS.get(self.group) or LEGACY.get(self.name, "新建供应商")

    @property
    def protocol(self) -> str:
        return self.profile.protocol

    @property
    def models(self) -> tuple[str, ...]:
        return self.profile.models

    @property
    def account(self) -> str:
        if not self.address:
            return self.name
        scope = self.name + "-" + self.custom_protocol if self.custom_protocol else self.name
        return scope + "-" + sha256(self.address.rstrip("/").encode()).hexdigest()[:20]


def _check_address(address: str) -> None:
    try:
        parsed = urlsplit(address)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and (parsed.port is None or parsed.port > 0)
            and not any(c.isspace() or c in "\\@?#" for c in address)
        ):
            return
    except ValueError:
        pass
    raise ValueError("请输入完整的 HTTPS 服务地址，去掉账号、查询参数和空格")


@dataclass(frozen=True)
class ProviderState:
    connection: Connection
    configured: bool
    environment_key: bool
    environment_url: bool
    preset_address: str


def inspect_provider(connection: Connection, store: SecretStore | None = None) -> ProviderState:
    profile = connection.profile
    env = default_env()
    url = env.get(profile.base_url_env, "").strip()
    if url:
        _check_address(url)
    model = env.get(profile.api_key_env.replace("API_KEY", "MODEL"), "")
    preset = _preset_address(connection.name) if profile.models else ""
    resolved = replace(
        connection,
        address=url.rstrip("/") or connection.address or preset,
        model=connection.model or model or profile.default_model,
    )
    has_key = bool(env.get(profile.api_key_env, "").strip())
    try:
        configured = has_key or bool((store or KeyringStore()).get(resolved.account))
    except LLMError as error:
        raise ValueError(error.user_message) from error
    return ProviderState(resolved, configured, has_key, bool(url), preset)


def provider_client(connection: Connection, store: SecretStore | None = None) -> LLMClient:
    profile = connection.profile
    env = default_env()
    url = env.get(profile.base_url_env, "").strip() or connection.address
    if not url:
        raise ValueError("请打开供应商设置，确认服务地址并填写密钥")
    _check_address(url)
    model = (
        connection.model
        or env.get(profile.api_key_env.replace("API_KEY", "MODEL"), "")
        or profile.default_model
    )
    if not model.strip():
        raise ValueError("请先在供应商设置中选择模型")
    if not env.get(profile.api_key_env, "").strip():
        account = replace(connection, address=url).account
        key = (store or KeyringStore()).get(account)
        if not key and not connection.address and connection.name in LEGACY:
            key = (store or KeyringStore()).get(profile.name)
        env[profile.api_key_env] = key or ""
    env[profile.base_url_env] = url
    resolved = replace(connection, address=url, model=model.strip())
    return open_client(replace(resolved.profile, default_model=resolved.model), env)


def _verify_tools(client: LLMClient, stop: Callable[[], bool]) -> None:
    """Prove a round trip using only a synthetic tool, never an open project."""
    name = "test_number"
    tool = ToolSpec(
        name,
        "获取一个六位数字",
        {"type": "object", "properties": {}, "additionalProperties": False},
    )
    request = LLMRequest(
        messages=(Message("user", "调用 test_number 一次，拿到结果后只回复该六位数字。"),),
        tools=(tool,),
        model=client.profile.default_model,
        max_tokens=1024,
    )
    reply = client.complete(request, stop)
    if reply.finish_reason != FinishReason.TOOL_CALLS or len(reply.tool_calls) != 1:
        raise ValueError("服务没有按要求调用测试工具，请换用支持工具调用的模型。")
    raw = reply.tool_calls[0]
    uid = raw.get("id")
    try:
        valid = json.loads(raw.get("arguments") or "{}") == {}
    except (ValueError, TypeError):
        valid = False
    if not valid or raw.get("name") != name or not isinstance(uid, str) or not uid.strip():
        raise ValueError("测试工具的名称、编号或参数无效，请检查协议。")
    number = str(randrange(100000, 1000000))
    followup = replace(
        request,
        messages=(
            *request.messages,
            Message("assistant", reply.text, calls=(Call(uid, name, {}),)),
            Message("tool", number, reply_to=uid),
        ),
    )
    result = client.complete(followup, stop)
    if (
        result.finish_reason != FinishReason.STOP
        or result.tool_calls
        or result.text.strip() != number
    ):
        raise ValueError("服务没有正确读取工具结果，请检查模型和协议。")


def configure_provider(
    connection: Connection,
    secret: str,
    test: bool,
    stop: Callable[[], bool],
    store: SecretStore | None = None,
    *,
    check_tools: bool = False,
) -> Connection:
    _check_address(connection.address)
    if not connection.model.strip():
        raise ValueError("请选择或输入模型名")
    vault = store or KeyringStore()
    state = inspect_provider(connection, vault)
    if state.connection.address != connection.address:
        raise ValueError("环境变量已指定地址，请重新打开设置")
    if state.environment_key and secret:
        raise ValueError("此档案由环境变量提供密钥，请先清空密钥输入框")
    if not state.configured and not secret:
        raise ValueError("请为此地址填写 API 密钥")
    if stop():
        raise ValueError("已取消")
    try:
        if test or check_tools:
            from mathagent.ai.secure_store import MemoryStore

            transient = MemoryStore({connection.account: secret}) if secret else vault
            if check_tools:
                checks = tuple(dict.fromkeys((connection.tool_check_id, *connection.tool_checks)))
                proposed = replace(connection, tool_checks=checks[:30])
                _verify_tools(provider_client(proposed, transient), stop)
                if stop():
                    raise ValueError("已取消")
                return proposed
            client = provider_client(connection, transient)
            reply = client.complete(
                LLMRequest(messages=(Message("user", "请只回复 OK"),), model=connection.model),
                should_stop=stop,
            )
            if reply.finish_reason != FinishReason.STOP or not reply.text.strip():
                raise ValueError("未收到完整文本，请核对模型和协议")
        elif secret:
            vault.set(connection.account, secret)
    except LLMError as error:
        raise ValueError(error.user_message) from error
    return connection
