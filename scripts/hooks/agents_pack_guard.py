"""Keep protected governance changes isolated from business-code changes."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

ROOT: Final[Path] = Path(__file__).resolve().parents[2]
PROTECTED_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(?:AGENTS\.md|docs/agents/|"
    r"(?:\.github/)?CODEOWNERS$|\.pre-commit-config\.yaml$|"
    r"\.github/workflows/)"
)
BUSINESS_PREFIXES: Final[tuple[str, ...]] = (
    "mathagent/",
    "packaging/",
    "scripts/",
    "tests/",
    "tools/",
)


def _normalized(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def protected_paths(paths: Sequence[str]) -> tuple[str, ...]:
    return tuple(
        sorted({_normalized(path) for path in paths if PROTECTED_PATTERN.match(_normalized(path))})
    )


def business_paths(paths: Sequence[str]) -> tuple[str, ...]:
    return tuple(
        sorted(
            {_normalized(path) for path in paths if _normalized(path).startswith(BUSINESS_PREFIXES)}
        )
    )


def validate_change_set(
    paths: Sequence[str],
    *,
    all_changed: Sequence[str] | None = None,
) -> list[str]:
    """Return errors when a protected change rides with business code."""
    protected = protected_paths(paths)
    if not protected:
        return []
    changed = all_changed if all_changed is not None else paths
    business = business_paths(changed)
    if not business:
        return []
    return [
        "受保护治理文件必须单独提交并由架构负责人审批，不能与业务代码同一 PR：",
        *[f"  - 治理: {path}" for path in protected],
        *[f"  - 业务: {path}" for path in business],
    ]


def _git_changed_files() -> list[str]:
    base = os.environ.get("BASE_SHA")
    head = os.environ.get("HEAD_SHA")
    if base and head:
        command = ["git", "diff", "--name-only", base, head]
    else:
        command = ["git", "diff", "--cached", "--name-only"]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if completed.returncode != 0:
        return []
    return [line for line in completed.stdout.splitlines() if line.strip()]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="files changed in the proposed commit")
    args = parser.parse_args(argv)
    changed = list(args.paths)
    errors = validate_change_set(changed, all_changed=_git_changed_files() or changed)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("agents-pack-guard: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
