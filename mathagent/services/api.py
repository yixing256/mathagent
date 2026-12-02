"""D（AI 接入层）的公共接入面。

别人只 import 这里：`from mathagent.services.api import ExplainService, ...`。
内部文件名与模块划分可以随时调整，只要这里的名字不变，接入方就不用改。
"""

from __future__ import annotations

from ..ai.secure_store import ChainStore, KeyringStore, MemoryStore, SecretStore
from .explain_result import DEFAULT_SYSTEM, ExplainOutcome, ExplainService, summary_line
from .solution_view import run_from_solution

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
    "run_from_solution",
    "summary_line",
]
