"""运行期资源解析与样式表装配（纯标准库，不依赖 Qt，便于静态校验）。

红线依据 00-base.md §6 / 10-role-ui.md §5：
- QSS / 图标路径只允许运行期解析（打包后位于 _internal），
  ❌ 禁止 Path(__file__).parent 拼绝对路径；
- 所有文件 IO 显式 encoding="utf-8"（Windows 中文环境默认 GBK）；
- 主题切换只在 token 层：load_stylesheet 换 [light]/[dark] 段，组件样式不复制。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Literal

Theme = Literal["light", "dark"]

_TOKEN_BLOCK = re.compile(r"/\*\s*@tokens\s*(.*?)@tokens-end\s*\*/", re.DOTALL)
_SECTION = re.compile(r"^\[([A-Za-z_][A-Za-z0-9_]*)\]\s*$")
_TOKEN_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$")
_PLACEHOLDER = re.compile(r"@([A-Za-z_][A-Za-z0-9_]*)@")


def resources_root() -> Path:
    """定位仓库根的 resources/ 目录。

    打包态优先用 PyInstaller 的 sys._MEIPASS；开发态从当前工作目录与
    启动脚本目录向上找。不使用 __file__，保证 onedir 下资源可解析。
    """
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(str(meipass)))
    candidates.append(Path.cwd())
    if sys.argv and sys.argv[0]:
        candidates.append(Path(sys.argv[0]).resolve().parent)
    seen: set[Path] = set()
    for base in candidates:
        for root in (base, base.parent):
            if root in seen:
                continue
            seen.add(root)
            candidate = root / "resources"
            if (candidate / "qss" / "tokens.qss").is_file():
                return candidate
    raise FileNotFoundError(
        "未找到 resources/qss/tokens.qss；请从仓库根目录启动，或检查打包 spec 的 datas。"
    )


def resource_path(*parts: str) -> Path:
    """返回 resources/ 下的运行期绝对路径（QSS、图标统一走这里）。"""
    return resources_root().joinpath(*parts)


def parse_tokens(text: str | None = None) -> dict[str, dict[str, str]]:
    """解析 tokens.qss 的 @tokens 段，返回 {section: {key: value}}。"""
    if text is None:
        text = resource_path("qss", "tokens.qss").read_text(encoding="utf-8")
    block = _TOKEN_BLOCK.search(text)
    if block is None:
        raise ValueError("tokens.qss 缺少 @tokens ... @tokens-end 段")
    sections: dict[str, dict[str, str]] = {}
    current = ""
    for raw in block.group(1).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        section = _SECTION.match(line)
        if section is not None:
            current = section.group(1)
            sections.setdefault(current, {})
            continue
        pair = _TOKEN_LINE.match(line)
        if pair is not None and current:
            sections[current][pair.group(1)] = pair.group(2)
    return sections


def tokens_for(theme: Theme, sections: dict[str, dict[str, str]] | None = None) -> dict[str, str]:
    """合并 [common] 与指定主题段；主题名非法时显式报错，不静默降级。"""
    if theme not in ("light", "dark"):
        raise ValueError(f"未知主题：{theme!r}（只允许 light / dark）")
    table = sections if sections is not None else parse_tokens()
    merged = dict(table.get("common", {}))
    merged.update(table.get(theme, {}))
    if not merged:
        raise ValueError(f"主题 {theme!r} 在 tokens.qss 中没有定义")
    return merged


def load_stylesheet(theme: Theme = "light") -> str:
    """把 components.qss 的占位符注入为真实 QSS；未定义令牌立即报错。"""
    tokens = tokens_for(theme)
    template = resource_path("qss", "components.qss").read_text(encoding="utf-8")

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in tokens:
            raise KeyError(f"components.qss 引用了未定义的令牌 @{key}@")
        return tokens[key]

    return _PLACEHOLDER.sub(replace, template)
