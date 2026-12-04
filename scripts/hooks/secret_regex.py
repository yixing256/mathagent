"""Scan repository text files for common credential shapes.

This is a deterministic fallback to ``detect-secrets``. It deliberately uses a
small set of high-confidence patterns so normal configuration examples do not
create noisy failures.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Final

ROOT: Final[Path] = Path(__file__).resolve().parents[2]
SELF: Final[Path] = Path(__file__).resolve()
SKIPPED_DIRECTORIES: Final[tuple[str, ...]] = (
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    ".venv-tools",
    "build",
    "dist",
)
SKIPPED_SUFFIXES: Final[tuple[str, ...]] = (
    ".bmp",
    ".dll",
    ".exe",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".pdf",
    ".png",
    ".pyc",
    ".webp",
    ".whl",
    ".zip",
)
ALLOW_MARKERS: Final[tuple[str, ...]] = (
    "${",
    "<",
    "allowlist secret",
    "changeme",
    "dummy",
    "example",
    "fake",
    "getenv(",
    "not-a-real",
    "placeholder",
    "replace-me",
    "your-",
    "your_",
)
COMPILED_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("OpenAI-style key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b")),
    ("bearer token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
    (
        "credential literal",
        re.compile(
            r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|"
            r"client[_-]?secret|password)\b\s*[:=]\s*"
            r"(?P<quote>['\"])(?P<value>[^'\"\r\n]{12,})(?P=quote)"
        ),
    ),
    ("credential URL", re.compile(r"(?i)https?://[^/\s:@]+:[^/\s@]{8,}@")),
)


def _git_files() -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        return [
            path
            for path in ROOT.rglob("*")
            if path.is_file() and not any(part in SKIPPED_DIRECTORIES for part in path.parts)
        ]
    return [
        ROOT / item.decode("utf-8", errors="surrogateescape")
        for item in completed.stdout.split(b"\0")
        if item
    ]


def _expand_paths(arguments: Sequence[str]) -> list[Path]:
    if not arguments:
        return _git_files()
    files: list[Path] = []
    for argument in arguments:
        path = Path(argument)
        if not path.is_absolute():
            path = ROOT / path
        if path.is_dir():
            files.extend(candidate for candidate in path.rglob("*") if candidate.is_file())
        elif path.is_file():
            files.append(path)
    return files


def _is_allowlisted(line: str) -> bool:
    lowered = line.lower()
    return any(marker in lowered for marker in ALLOW_MARKERS)


def scan_file(path: Path) -> list[tuple[int, str]]:
    """Return ``(line_number, reason)`` findings for one text file."""
    if path.resolve() == SELF or path.suffix.lower() in SKIPPED_SUFFIXES:
        return []
    try:
        data = path.read_bytes()
    except OSError:
        return []
    if b"\0" in data:
        return []
    text = data.decode("utf-8", errors="replace")
    findings: list[tuple[int, str]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if _is_allowlisted(line):
            continue
        for reason, pattern in COMPILED_PATTERNS:
            if pattern.search(line):
                findings.append((line_number, reason))
    return findings


def scan_paths(paths: Iterable[Path]) -> list[str]:
    """Scan paths and return stable, user-facing diagnostics."""
    diagnostics: list[str] = []
    seen: set[Path] = set()
    for path in paths:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        for line_number, reason in scan_file(path):
            try:
                display = path.relative_to(ROOT).as_posix()
            except ValueError:
                display = str(path)
            diagnostics.append(f"{display}:{line_number}: {reason}")
    return sorted(diagnostics)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="files or directories; defaults to tracked files")
    args = parser.parse_args(argv)
    diagnostics = scan_paths(_expand_paths(args.paths))
    if diagnostics:
        print("发现疑似密钥，请改为环境变量或凭据管理器：", file=sys.stderr)
        for diagnostic in diagnostics:
            print(f"  {diagnostic}", file=sys.stderr)
        return 1
    print("secret-regex: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
