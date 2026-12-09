"""Reject PyInstaller specifications that violate the Windows release contract."""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, cast

ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_SPECS: Final[Path] = ROOT / "packaging"
REQUIRED_SCIENTIFIC_PACKAGES: Final[frozenset[str]] = frozenset(
    {"PySide6", "scipy", "numpy", "sklearn"}
)


class SpecContractError(ValueError):
    """Raised when a specification is syntactically or contractually invalid."""


def _call_name(node: ast.Call) -> str | None:
    return node.func.id if isinstance(node.func, ast.Name) else None


def _keyword(call: ast.Call, name: str) -> ast.keyword | None:
    return next((keyword for keyword in call.keywords if keyword.arg == name), None)


def _constant_keyword(call: ast.Call, name: str) -> object | None:
    keyword = _keyword(call, name)
    if keyword is None:
        return None
    return cast(object, ast.literal_eval(keyword.value))


def _literal_strings(node: ast.expr) -> set[str]:
    try:
        value = cast(object, ast.literal_eval(node))
    except (ValueError, TypeError):
        return set()
    if isinstance(value, str):
        return {value}
    if isinstance(value, tuple | list):
        return {item for item in value if isinstance(item, str)}
    return set()


def _loop_collected_packages(tree: ast.AST) -> set[str]:
    collected: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.For) or not isinstance(node.target, ast.Name):
            continue
        package_names = _literal_strings(node.iter)
        if not package_names:
            continue
        for statement in node.body:
            for call in (item for item in ast.walk(statement) if isinstance(item, ast.Call)):
                if _call_name(call) != "collect_all" or not call.args:
                    continue
                argument = call.args[0]
                if isinstance(argument, ast.Name) and argument.id == node.target.id:
                    collected.update(package_names)
    return collected


def validate_spec_text(text: str, *, source: str = "<spec>") -> list[str]:
    """Return contract violations for one PyInstaller spec."""
    try:
        tree = ast.parse(text, filename=source)
    except SyntaxError as error:
        return [f"{source}:{error.lineno or 1}: Python 语法错误: {error.msg}"]

    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    calls_by_name: dict[str, list[ast.Call]] = {}
    for call in calls:
        name = _call_name(call)
        if name is not None:
            calls_by_name.setdefault(name, []).append(call)

    errors: list[str] = []
    for required in ("Analysis", "PYZ", "EXE", "COLLECT"):
        if required not in calls_by_name:
            errors.append(f"{source}: 缺少 PyInstaller {required} 调用")

    exe_calls = calls_by_name.get("EXE", [])
    if exe_calls:
        exe = exe_calls[0]
        console = _constant_keyword(exe, "console")
        upx = _constant_keyword(exe, "upx")
        exclude_binaries = _constant_keyword(exe, "exclude_binaries")
        if console is not False:
            errors.append(f"{source}:{exe.lineno}: EXE 必须显式设置 console=False")
        if upx is not False:
            errors.append(f"{source}:{exe.lineno}: EXE 必须显式设置 upx=False")
        if exclude_binaries is not True:
            errors.append(
                f"{source}:{exe.lineno}: EXE 必须设置 exclude_binaries=True，"
                "以保持 onedir 交付形态"
            )

    for call in calls_by_name.get("COLLECT", []):
        if _constant_keyword(call, "upx") is not False:
            errors.append(f"{source}:{call.lineno}: COLLECT 必须显式设置 upx=False")

    collected_packages: set[str] = set()
    for call in calls_by_name.get("collect_all", []):
        if call.args and isinstance(call.args[0], ast.Constant):
            value = call.args[0].value
            if isinstance(value, str):
                collected_packages.add(value)
    collected_packages.update(_loop_collected_packages(tree))
    missing_packages = sorted(REQUIRED_SCIENTIFIC_PACKAGES - collected_packages)
    if missing_packages:
        errors.append(f"{source}: collect_all 缺少科学栈/Qt 包: {', '.join(missing_packages)}")

    for node in ast.walk(tree):
        if not isinstance(node, ast.keyword):
            continue
        if node.arg == "console" and isinstance(node.value, ast.Constant) and node.value.value:
            errors.append(f"{source}:{node.lineno}: 禁止 console=True")
        if node.arg == "upx" and isinstance(node.value, ast.Constant) and node.value.value:
            errors.append(f"{source}:{node.lineno}: 禁止启用 UPX")

    if "--onefile" in text:
        errors.append(f"{source}: 禁止 onefile 交付形态")
    return errors


def _expand_paths(paths: Sequence[str]) -> list[Path]:
    if not paths:
        return sorted(DEFAULT_SPECS.glob("*.spec"))
    expanded: list[Path] = []
    for value in paths:
        path = Path(value)
        if not path.is_absolute():
            path = ROOT / path
        if path.is_dir():
            expanded.extend(sorted(path.glob("*.spec")))
        else:
            expanded.append(path)
    return expanded


def check_paths(paths: Sequence[str]) -> list[str]:
    errors: list[str] = []
    for path in _expand_paths(paths):
        if not path.is_file():
            errors.append(f"{path}: 文件不存在")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            errors.append(f"{path}: 无法读取: {error}")
            continue
        try:
            display = path.relative_to(ROOT).as_posix()
        except ValueError:
            display = str(path)
        errors.extend(validate_spec_text(text, source=display))
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="spec files or directories")
    args = parser.parse_args(argv)
    errors = check_paths(args.paths)
    if errors:
        print("PyInstaller spec 检查失败：", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print("spec-guard: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
