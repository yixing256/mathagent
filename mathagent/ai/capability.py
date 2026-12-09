"""ai/capability.py — 能力矩阵，唯一事实源。

矩阵说 supported 的必须有用例，说 unsupported 的必须有拒绝用例（tests/contract）。
unknown 一律不下发字段、不静默降级。
"""

from __future__ import annotations

from collections.abc import Iterable

from .contracts import Capability
from .errors import UnsupportedCapability

DIMENSIONS: tuple[str, ...] = (
    "system_field",
    "max_tokens",
    "stop",
    "stream",
    "tools",
    "json_mode",
    "vision",
    "thinking",
    "usage",
    "cancel",
)


class Capabilities(dict[str, Capability]):
    """未声明的维度一律视为 unknown。"""

    def __init__(self, values: dict[str, Capability] | None = None, profile: str = ""):
        super().__init__()
        self.profile = profile
        for name, value in (values or {}).items():
            if name not in DIMENSIONS:
                raise ValueError(f"unknown capability: {name}")
            self[name] = value

    def of(self, name: str) -> Capability:
        return self.get(name, Capability.UNKNOWN)

    def supports(self, name: str) -> bool:
        return self.of(name) is Capability.SUPPORTED

    def require(self, name: str) -> None:
        """调用方明确需要这个能力时：只有 supported 放行。

        unknown 也拦：不下发字段等于静默降级，用户会拿到一个「少了东西」的回答，
        却不知道少了什么。宁可让他先去测一次。
        """
        state = self.of(name)
        if state is Capability.SUPPORTED:
            return
        raise UnsupportedCapability(
            name, self.profile, known_unsupported=state is Capability.UNSUPPORTED
        )

    def require_all(self, names: Iterable[str]) -> None:
        for name in names:
            self.require(name)

    def missing_dimensions(self) -> list[str]:
        return [d for d in DIMENSIONS if d not in self]
