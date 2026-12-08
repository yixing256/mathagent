"""D（AI 接入层）的公共接入面。

别人只 import 这里：`from mathagent.services.api import ExplainService, ...`。
内部文件名与模块划分可以随时调整，只要这里的名字不变，接入方就不用改。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping

from ..ai.client import LLMClient, default_env, open_client
from ..ai.errors import LLMError, LLMErrorCode
from ..ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE
from ..ai.secure_store import ChainStore, KeyringStore, MemoryStore, SecretStore
from .explain_result import DEFAULT_SYSTEM, ExplainOutcome, ExplainService, summary_line
from .solution_view import run_from_record, run_from_solution

#: 契约版本。字段或文案有破坏性改动时才加一，参考 docs/d-b-contract.md 的冻结说明。
AI_API_VERSION = "1.0"

__all__ = [
    "AI_API_VERSION",
    "DEFAULT_SYSTEM",
    "ChainStore",
    "ExplainOutcome",
    "ExplainService",
    "KeyringStore",
    "MemoryStore",
    "SecretStore",
    "build_client",
    "run_from_record",
    "run_from_solution",
    "summary_line",
]


def build_client(
    protocol: str,
    model: str | None,
    env: Mapping[str, str] | None = None,
    store: SecretStore | None = None,
) -> LLMClient:
    """按接口类型和用户选的模型组一个 client；省得 B 去碰内部档位。

    内置档位的 default_model 是空的，必须在这里把设置页里的模型名带进来，
    否则 settings_state() 会一直说「还没有选择模型」。env 不传时读进程环境
    变量并用本机 .env 补齐，和直接构造 client 的兜底顺序一致。
    """
    kind = protocol.strip().lower()
    if kind in ("openai", "openai-compatible"):
        profile = OPENAI_COMPATIBLE
    elif kind in ("anthropic", "anthropic-compatible"):
        profile = ANTHROPIC_COMPATIBLE
    else:
        raise LLMError(
            LLMErrorCode.INVALID_REQUEST,
            f"unknown protocol: {protocol}",
            user_message="接口类型只能选「OpenAI 兼容」或「Anthropic 兼容」。",
        )
    if model is None:
        env = default_env() if env is None else env
        model = env.get(profile.api_key_env.replace("API_KEY", "MODEL"), "")
    profile = dataclasses.replace(profile, default_model=model.strip())
    return open_client(profile, env, store=store)
