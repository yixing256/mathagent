"""Validate a Conventional Commits message."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

ALLOWED_TYPES: Final[tuple[str, ...]] = (
    "feat",
    "fix",
    "docs",
    "style",
    "refactor",
    "perf",
    "test",
    "build",
    "ci",
    "chore",
    "revert",
)
SUBJECT_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<type>{'|'.join(ALLOWED_TYPES)})"
    r"(?:\((?P<scope>[A-Za-z0-9][A-Za-z0-9._/-]{0,31})\))?"
    r"(?P<breaking>!)?: (?P<subject>\S.*)$"
)
MAX_HEADER_LENGTH: Final[int] = 72


def validate_message(message: str) -> list[str]:
    """Return validation errors for one commit message."""
    lines = message.splitlines()
    header = lines[0] if lines else ""
    errors: list[str] = []
    match = SUBJECT_PATTERN.fullmatch(header)
    if match is None:
        errors.append("标题必须符合 type(scope): subject，type 仅限 " + "|".join(ALLOWED_TYPES))
    if len(header) > MAX_HEADER_LENGTH:
        errors.append(f"标题不能超过 {MAX_HEADER_LENGTH} 个字符")
    if header.endswith((".", "。")):
        errors.append("标题结尾不要加句号")
    if len(lines) > 1 and lines[1].strip():
        errors.append("标题与正文之间必须留一个空行")
    if lines and lines[0].lower().startswith(("wip", "merge ")):
        errors.append("请使用可审计的 Conventional Commits 标题")
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("message_file", help="path written by the commit-msg hook")
    args = parser.parse_args(argv)
    path = Path(args.message_file)
    try:
        message = path.read_text(encoding="utf-8")
    except OSError as read_error:
        print(f"无法读取提交信息: {read_error}", file=sys.stderr)
        return 1
    errors = validate_message(message)
    if errors:
        print("提交信息不合规：", file=sys.stderr)
        for issue in errors:
            print(f"  - {issue}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
