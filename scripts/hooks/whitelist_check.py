"""Enforce the approved dependency list for runtime imports and pyproject."""

from __future__ import annotations

import argparse
import ast
import re
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Final

ROOT: Final[Path] = Path(__file__).resolve().parents[2]
LOCAL_WHITELIST: Final[Path] = ROOT / "config" / "dependency-whitelist.toml"
GOVERNED_WHITELIST: Final[Path] = ROOT / "docs" / "agents" / "dependency-whitelist.txt"
DEFAULT_PYPROJECT: Final[Path] = ROOT / "pyproject.toml"
DEFAULT_SOURCES: Final[Path] = ROOT / "mathagent"
FORBIDDEN_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "cx_freeze",
        "electron",
        "nuitka",
        "pybind11",
        "pyo3",
        "pyqt5",
        "pyqt6",
        "pywebview",
        "react",
        "tauri",
        "vue",
        "webview",
    }
)
DISTRIBUTION_IMPORTS: Final[dict[str, tuple[str, ...]]] = {
    "detect-secrets": ("detect_secrets",),
    "keyring": ("keyring",),
    "matplotlib": ("matplotlib",),
    "numpy": ("numpy",),
    "openpyxl": ("openpyxl",),
    "ortools": ("ortools",),
    "pandas": ("pandas",),
    "pre-commit": ("pre_commit",),
    "pydantic": ("pydantic",),
    "pyinstaller": ("PyInstaller",),
    "pyqtgraph": ("pyqtgraph",),
    "pyside6": ("PySide6",),
    "pytest": ("pytest",),
    "pytest-cov": ("pytest_cov",),
    "pytest-qt": ("pytestqt",),
    "python-docx": ("docx",),
    "python-dotenv": ("dotenv",),
    "ruff": ("ruff",),
    "scikit-learn": ("sklearn",),
    "scipy": ("scipy",),
    "statsmodels": ("statsmodels",),
}
REQUIREMENT_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)" r"(?P<specifier>\s*(?:[<>=!~].*)?)$"
)


def canonical_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def import_names(distribution: str) -> tuple[str, ...]:
    normalized = canonical_name(distribution)
    return DISTRIBUTION_IMPORTS.get(normalized, (normalized.replace("-", "_"),))


def _parse_requirement(requirement: str) -> tuple[str, str]:
    cleaned = requirement.split(";", 1)[0].strip()
    match = REQUIREMENT_PATTERN.fullmatch(cleaned)
    if match is None:
        raise ValueError(f"无法解析依赖声明: {requirement!r}")
    return canonical_name(match.group("name")), match.group("specifier").strip()


def _plain_whitelist(text: str) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = {group: set() for group in ("runtime", "build", "dev")}
    current = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            continue
        if current in groups:
            name, _specifier = _parse_requirement(line)
            groups[current].add(name)
    return groups


def load_whitelist(path: Path) -> dict[str, set[str]]:
    text = path.read_text(encoding="utf-8")
    try:
        payload = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return _plain_whitelist(text)
    groups: dict[str, set[str]] = {}
    for group in ("runtime", "build", "dev"):
        values = payload.get(group)
        if isinstance(values, dict):
            values = values.get("dependencies")
        if not isinstance(values, list):
            raise ValueError(f"{path}: [{group}] 必须是字符串数组")
        if not all(isinstance(item, str) for item in values):
            raise ValueError(f"{path}: [{group}] 只能包含字符串")
        try:
            groups[group] = {_parse_requirement(item)[0] for item in values}
        except ValueError as error:
            raise ValueError(f"{path}: [{group}] 包含无效依赖: {error}") from error
    return groups


def _declared_dependencies(pyproject: Path) -> dict[str, list[str]]:
    payload = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    project = payload.get("project")
    if not isinstance(project, dict):
        raise ValueError(f"{pyproject}: 缺少 [project]")
    runtime = project.get("dependencies", [])
    if not isinstance(runtime, list) or not all(isinstance(item, str) for item in runtime):
        raise ValueError(f"{pyproject}: project.dependencies 必须是字符串数组")
    optional = project.get("optional-dependencies", {})
    if not isinstance(optional, dict):
        raise ValueError(f"{pyproject}: optional-dependencies 必须是表")
    declared = {"runtime": runtime}
    for group in ("build", "dev"):
        requirements = optional.get(group, [])
        if not isinstance(requirements, list) or not all(
            isinstance(item, str) for item in requirements
        ):
            raise ValueError(f"{pyproject}: optional-dependencies.{group} 必须是字符串数组")
        declared[group] = requirements
    return declared


def _validate_requirement(
    requirement: str,
    *,
    group: str,
    allowed: set[str],
) -> list[str]:
    errors: list[str] = []
    name, specifier = _parse_requirement(requirement)
    if group == "runtime" and name not in allowed:
        errors.append(f"运行依赖不在白名单 [{group}]: {name}")
    if group == "build" and name not in allowed:
        errors.append(f"构建依赖不在白名单 [{group}]: {name}")
    if group == "dev" and name not in allowed:
        errors.append(f"开发依赖不在白名单 [{group}]: {name}")
    if ">=" not in specifier or "<" not in specifier:
        errors.append(f"依赖必须同时设置下限和上限: {requirement}")
    return errors


def _imports(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".", 1)[0])
    return names


def _source_files(paths: Sequence[str]) -> list[Path]:
    if not paths:
        return sorted(DEFAULT_SOURCES.rglob("*.py"))
    files: list[Path] = []
    for value in paths:
        path = Path(value)
        if not path.is_absolute():
            path = ROOT / path
        if path.is_dir():
            files.extend(sorted(path.rglob("*.py")))
        elif path.suffix == ".py" and path.is_file():
            files.append(path)
    return files


def check_dependencies(
    *,
    whitelist_path: Path | None = None,
    pyproject_path: Path = DEFAULT_PYPROJECT,
    source_paths: Sequence[str] = (),
) -> list[str]:
    """Return all dependency-policy violations."""
    errors: list[str] = []
    selected_whitelist = whitelist_path or (
        GOVERNED_WHITELIST if GOVERNED_WHITELIST.is_file() else LOCAL_WHITELIST
    )
    try:
        whitelist = load_whitelist(selected_whitelist)
        declared = _declared_dependencies(pyproject_path)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as error:
        return [str(error)]

    for group, requirements in declared.items():
        allowed = whitelist[group]
        if group == "dev":
            allowed = whitelist["dev"] | whitelist["build"]
        for requirement in requirements:
            errors.extend(
                _validate_requirement(
                    requirement,
                    group=group,
                    allowed=allowed,
                )
            )

    allowed_imports = {
        module
        for group in ("runtime", "build", "dev")
        for distribution in whitelist[group]
        for module in import_names(distribution)
    }
    stdlib = set(sys.stdlib_module_names)
    local = {"mathagent"}
    for path in _source_files(source_paths):
        for module in sorted(_imports(path)):
            normalized = module.lower()
            if module in stdlib or module in local or normalized in FORBIDDEN_IMPORTS:
                if normalized in FORBIDDEN_IMPORTS:
                    errors.append(f"{path}: 禁止使用的依赖 import: {module}")
                continue
            if module not in allowed_imports:
                try:
                    display = path.relative_to(ROOT).as_posix()
                except ValueError:
                    display = str(path)
                errors.append(f"{display}: import 不在依赖白名单: {module}")
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--whitelist",
        type=Path,
        default=None,
        help="approved dependency file; defaults to the governed file when present",
    )
    parser.add_argument("paths", nargs="*", help="Python files to inspect")
    args = parser.parse_args(argv)
    errors = check_dependencies(
        whitelist_path=args.whitelist,
        source_paths=args.paths,
    )
    if errors:
        print("依赖白名单检查失败：", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print("dependency-whitelist: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
