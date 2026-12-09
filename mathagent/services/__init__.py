"""Service layer with lazy compatibility exports for the AI explanation API."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from .api import (
        AI_API_VERSION as AI_API_VERSION,
    )
    from .api import (
        DEFAULT_SYSTEM as DEFAULT_SYSTEM,
    )
    from .api import (
        ChainStore as ChainStore,
    )
    from .api import (
        ExplainOutcome as ExplainOutcome,
    )
    from .api import (
        ExplainService as ExplainService,
    )
    from .api import (
        KeyringStore as KeyringStore,
    )
    from .api import (
        MemoryStore as MemoryStore,
    )
    from .api import (
        SecretStore as SecretStore,
    )
    from .api import (
        run_from_solution as run_from_solution,
    )
    from .api import (
        summary_line as summary_line,
    )

_API_EXPORTS: Final[frozenset[str]] = frozenset(
    {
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
    }
)

__all__ = tuple(sorted(_API_EXPORTS))


def __getattr__(name: str) -> object:
    if name not in _API_EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module("mathagent.services.api"), name)
    globals()[name] = value
    return value
