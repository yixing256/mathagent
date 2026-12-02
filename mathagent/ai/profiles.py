"""ai/profiles.py — 厂商档案：名称、协议、环境变量名、默认参数、能力矩阵。

不含密钥，也不硬编码 base_url（只给环境变量名），符合 00-base §7。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .capability import Capabilities
from .contracts import Capability
from .errors import LLMError, LLMErrorCode


@dataclass(frozen=True)
class ProviderProfile:
    name: str
    protocol: str  # "openai" | "anthropic"
    api_key_env: str
    base_url_env: str
    default_model: str = ""
    models: tuple[str, ...] = ()
    defaults: Mapping[str, float] = field(default_factory=dict)
    capabilities: Capabilities = field(default_factory=Capabilities)


def _caps(profile: str, **values: Capability) -> Capabilities:
    return Capabilities(values, profile=profile)


OPENAI_COMPATIBLE = ProviderProfile(
    name="openai-compatible",
    protocol="openai",
    api_key_env="MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE",
    base_url_env="MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE",
    default_model="",
    defaults={"temperature": 0.2, "max_tokens": 600},
    capabilities=_caps(
        "openai-compatible",
        system_field=Capability.SUPPORTED,  # 作为 role=system 消息
        max_tokens=Capability.SUPPORTED,  # 字段名 max_tokens
        stop=Capability.SUPPORTED,  # 字段名 stop
        stream=Capability.SUPPORTED,
        # 2026-12-01 deepseek-flash 实测：带 tools 的请求返回了 tool_call
        tools=Capability.SUPPORTED,
        json_mode=Capability.SUPPORTED,  # 实测返回 {"ok": true}，注意推理模型要先给够 max_tokens
        # 2026-12-01 deepseek-flash 实测：三色块图 base64 走 image_url 能认出「红、绿、蓝」
        vision=Capability.SUPPORTED,
        # 实测接受 thinking.type=disabled/enabled（私有字段，非标准 OpenAI 字段）
        thinking=Capability.SUPPORTED,
        usage=Capability.SUPPORTED,
        cancel=Capability.SUPPORTED,
    ),
)

ANTHROPIC_COMPATIBLE = ProviderProfile(
    name="anthropic-compatible",
    protocol="anthropic",
    api_key_env="MATHAGENT_LLM_API_KEY_ANTHROPIC_COMPATIBLE",
    base_url_env="MATHAGENT_LLM_BASE_URL_ANTHROPIC_COMPATIBLE",
    default_model="",
    defaults={"temperature": 0.2, "max_tokens": 600},
    capabilities=_caps(
        "anthropic-compatible",
        system_field=Capability.SUPPORTED,  # 独立 system 字段
        max_tokens=Capability.SUPPORTED,  # 必填
        stop=Capability.SUPPORTED,  # stop_sequences
        stream=Capability.SUPPORTED,
        tools=Capability.UNKNOWN,
        # Anthropic 兼容协议没有 response_format：不假装支持，明确拒绝。
        json_mode=Capability.UNSUPPORTED,
        vision=Capability.UNKNOWN,
        thinking=Capability.UNKNOWN,
        usage=Capability.SUPPORTED,
        cancel=Capability.SUPPORTED,
    ),
)


class ProfileRegistry:
    def __init__(
        self,
        profiles: tuple[ProviderProfile, ...] = (
            OPENAI_COMPATIBLE,
            ANTHROPIC_COMPATIBLE,
        ),
    ):
        self._items = {p.name: p for p in profiles}

    def get(self, name: str) -> ProviderProfile:
        try:
            return self._items[name]
        except KeyError as exc:
            raise LLMError(
                LLMErrorCode.INVALID_REQUEST,
                f"unknown profile {name}",
                user_message=f"没有名为「{name}」的模型档案。",
            ) from exc

    def names(self) -> list[str]:
        return list(self._items)

    def all(self) -> list[ProviderProfile]:
        return list(self._items.values())


def base_url_from_env(
    profile: ProviderProfile, env: Mapping[str, str], allow_insecure_local: bool = False
) -> str:
    """只认环境变量里的地址；非 https 直接拒绝（127.0.0.1 需显式放行）。"""
    raw = (env.get(profile.base_url_env) or "").strip()
    if not raw:
        raise LLMError(
            LLMErrorCode.AUTH,
            f"{profile.base_url_env} is empty",
            user_message="还没有填写服务地址，请在设置里填写。",
        )
    parsed = urlsplit(raw)
    if parsed.scheme.lower() == "https":
        return raw.rstrip("/")
    # 逐字判断 hostname：startswith 会把 http://127.0.0.1.evil.com 也放过去
    local = (parsed.hostname or "") in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme.lower() == "http" and local and allow_insecure_local:
        return raw.rstrip("/")
    raise LLMError(
        LLMErrorCode.INVALID_REQUEST,
        f"insecure base url: {raw}",
        user_message="服务地址必须以 https:// 开头。",
    )


def api_key_from_env(profile: ProviderProfile, env: Mapping[str, str]) -> str:
    key = (env.get(profile.api_key_env) or "").strip()
    if not key:
        raise LLMError(
            LLMErrorCode.AUTH,
            f"{profile.api_key_env} is empty",
            user_message="还没有配置密钥，请在设置里填写。",
        )
    return key
