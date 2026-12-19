"""ai/profiles.py — 厂商档案：名称、协议、环境变量名、默认参数、能力矩阵。

不含密钥，也不硬编码 base_url（只给环境变量名），符合 00-base §7。

能力矩阵分两层：
1. ``profile.capabilities`` = **协议默认**：只写这个协议本身保证的字段，
   其余一律 unknown。任何模型都能用，但保守。
2. ``MODEL_CAPABILITIES`` = **模型实测**：只登记我们真打过、并写了日期的模型，
   按最长前缀匹配。没命中就退回协议默认——宁可说「不知道」，也别把别家的
   实测结论套过去（出错的形态是字段被静默丢掉，用户查不出来）。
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
    # 协议默认（保守）：没实测过的模型一律按这份来
    capabilities: Capabilities = field(default_factory=Capabilities)
    # 模型实测表：前缀小写 -> 该模型的能力；命中就覆盖协议默认
    model_capabilities: Mapping[str, Capabilities] = field(default_factory=dict)
    # Runtime checks are exact and scoped by the connection, never a model prefix.
    tested_tools: str = ""


def _caps(profile: str, **values: Capability) -> Capabilities:
    return Capabilities(values, profile=profile)


# 协议本身保证的字段。tools/json_mode/vision/thinking/usage 都不在这里：
# 这些是「服务实现」决定的，不是一个协议名能保证的。
OPENAI_PROTOCOL_DEFAULTS = _caps(
    "openai-compatible",
    system_field=Capability.SUPPORTED,  # 作为 role=system 消息，协议有定义
    max_tokens=Capability.SUPPORTED,  # 字段名 max_tokens
    stop=Capability.SUPPORTED,  # 字段名 stop
    stream=Capability.SUPPORTED,
    cancel=Capability.SUPPORTED,  # 客户端断开即可
    # 以下五项由服务实现决定，协议名保证不了：没实测就写 unknown
    tools=Capability.UNKNOWN,
    json_mode=Capability.UNKNOWN,
    vision=Capability.UNKNOWN,
    thinking=Capability.UNKNOWN,
    usage=Capability.UNKNOWN,
)

ANTHROPIC_PROTOCOL_DEFAULTS = _caps(
    "anthropic-compatible",
    system_field=Capability.SUPPORTED,  # 独立 system 字段
    max_tokens=Capability.SUPPORTED,  # 必填
    stop=Capability.SUPPORTED,  # stop_sequences
    stream=Capability.SUPPORTED,
    cancel=Capability.SUPPORTED,
    # Anthropic 兼容协议没有 response_format：不假装支持，明确拒绝。
    json_mode=Capability.UNSUPPORTED,
    tools=Capability.UNKNOWN,
    vision=Capability.UNKNOWN,
    thinking=Capability.UNKNOWN,
    usage=Capability.UNKNOWN,
)


# 模型实测表：键是 (协议, 模型名前缀小写)，值是该模型实测到的能力。
# 加一行的规矩：真跑过一次、把日期写进注释、在 tests/contract 里补一条断言。
MODEL_CAPABILITIES: dict[tuple[str, str], Capabilities] = {
    # 2026-12-01 / 2026-12-03 实测：stream、tools（返回 tool_call）、json_mode
    # （返回 {"ok": true}，推理模型要先给够 max_tokens）、vision（三色块认得出
    # 红绿蓝）、usage（含 prompt_cache_hit_tokens）、thinking（私有字段
    # thinking.type=disabled/enabled）。
    ("openai", "deepseek-flash"): _caps(
        "deepseek-flash",
        system_field=Capability.SUPPORTED,
        max_tokens=Capability.SUPPORTED,
        stop=Capability.SUPPORTED,
        stream=Capability.SUPPORTED,
        tools=Capability.SUPPORTED,
        json_mode=Capability.SUPPORTED,
        vision=Capability.SUPPORTED,
        thinking=Capability.SUPPORTED,
        usage=Capability.SUPPORTED,
        cancel=Capability.SUPPORTED,
    ),
    # 2026-12-01 只测到 stream / usage / max_tokens：工具、JSON、视觉都还没验过，
    # 所以留 unknown，不跟着 flash 一起写死。
    ("openai", "deepseek-chat"): _caps(
        "deepseek-chat",
        system_field=Capability.SUPPORTED,
        max_tokens=Capability.SUPPORTED,
        stop=Capability.SUPPORTED,
        stream=Capability.SUPPORTED,
        usage=Capability.SUPPORTED,
        cancel=Capability.SUPPORTED,
    ),
}


_OPENAI_MODEL_CAPS: dict[str, Capabilities] = {
    prefix: caps for (protocol, prefix), caps in MODEL_CAPABILITIES.items() if protocol == "openai"
}

OPENAI_COMPATIBLE = ProviderProfile(
    name="openai-compatible",
    protocol="openai",
    api_key_env="MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE",
    base_url_env="MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE",
    default_model="",
    defaults={"temperature": 0.2, "max_tokens": 600},
    capabilities=OPENAI_PROTOCOL_DEFAULTS,
    model_capabilities=_OPENAI_MODEL_CAPS,
)

ANTHROPIC_COMPATIBLE = ProviderProfile(
    name="anthropic-compatible",
    protocol="anthropic",
    api_key_env="MATHAGENT_LLM_API_KEY_ANTHROPIC_COMPATIBLE",
    base_url_env="MATHAGENT_LLM_BASE_URL_ANTHROPIC_COMPATIBLE",
    default_model="",
    defaults={"temperature": 0.2, "max_tokens": 600},
    capabilities=ANTHROPIC_PROTOCOL_DEFAULTS,
)


def workbench_profile(name: str, protocol: str, models: tuple[str, ...] = ()) -> ProviderProfile:
    """Give each saved provider its own environment and protocol capability defaults."""
    if protocol not in ("openai", "anthropic"):
        raise LLMError(LLMErrorCode.INVALID_REQUEST, "unknown provider protocol")
    suffix = name.upper().replace("-", "_")
    return ProviderProfile(
        name=name,
        protocol=protocol,
        api_key_env=f"MATHAGENT_LLM_API_KEY_{suffix}",
        base_url_env=f"MATHAGENT_LLM_BASE_URL_{suffix}",
        default_model=models[0] if models else "",
        models=models,
        defaults={"max_tokens": 8192},
        capabilities=(
            ANTHROPIC_PROTOCOL_DEFAULTS if protocol == "anthropic" else OPENAI_PROTOCOL_DEFAULTS
        ),
    )


_DEEPSEEK_MODELS = ("deepseek-flash", "deepseek-v4-pro")
_QWEN_MODELS = ("qwen-plus", "qwen-flash", "qwen3.7-plus", "qwen4-max")
WORKBENCH_PROFILES = (
    workbench_profile("deepseek", "openai", _DEEPSEEK_MODELS),
    workbench_profile("qwen", "openai", _QWEN_MODELS),
    workbench_profile("deepseek-anthropic", "anthropic", _DEEPSEEK_MODELS),
    workbench_profile("qwen-anthropic", "anthropic", _QWEN_MODELS),
    OPENAI_COMPATIBLE,
    ANTHROPIC_COMPATIBLE,
)


_PREFIX_BOUNDARIES = "-._:/"


def _prefix_hit(wanted: str, prefix: str) -> bool:
    """前缀匹配要落在词边界上：`deepseek-flash` 不该认领 `deepseek-flashlite`。"""
    if not prefix or not wanted.startswith(prefix):
        return False
    rest = wanted[len(prefix) :]
    return not rest or rest[0] in _PREFIX_BOUNDARIES


def capabilities_for(profile: ProviderProfile, model: str) -> Capabilities:
    """按最长前缀匹配模型实测表；没命中就退回协议默认（保守）。"""
    base = _model_capabilities(profile, model)
    if profile.tested_tools and profile.tested_tools == model.strip():
        return Capabilities({**base, "tools": Capability.SUPPORTED}, profile.name)
    return base


def _model_capabilities(profile: ProviderProfile, model: str) -> Capabilities:
    wanted = (model or "").strip().lower()
    # Only the measured switch, not tools/usage, carries over to this preset.
    if profile.name == "deepseek" and profile.protocol == "openai" and wanted == "deepseek-flash":
        return Capabilities(
            {
                **profile.capabilities,
                "thinking": MODEL_CAPABILITIES[("openai", wanted)].of("thinking"),
            },
            profile.name,
        )
    best_prefix = ""
    best: Capabilities | None = None
    for prefix, caps in profile.model_capabilities.items():
        if _prefix_hit(wanted, prefix) and len(prefix) > len(best_prefix):
            best_prefix, best = prefix, caps
    return best if best is not None else profile.capabilities


def verified_model(profile: ProviderProfile, model: str) -> str | None:
    """返回命中的实测模型前缀；没命中返回 None（界面据此提示「还没实测过」）。"""
    wanted = (model or "").strip().lower()
    if not wanted:
        return None
    hits = [prefix for prefix in profile.model_capabilities if _prefix_hit(wanted, prefix)]
    if not hits:
        return None
    return max(hits, key=len)


def model_note(profile: ProviderProfile, model: str) -> str:
    """给设置页的一行说明；界面不实现也能照常工作。"""
    if not (model or "").strip():
        return "还没有选择模型，请在设置里填写。"
    matched = verified_model(profile, model)
    if matched:
        return f"这个模型（{matched}）测过了，支持的功能按实测放开。"
    return "这个模型还没实测过：工具、JSON 这类功能会先按不支持处理，需要的话先测一次。"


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
