"""scripts/gates.py — 一条命令跑完所有门禁，本地和 CI 用同一套数字。

为什么要有这个：门禁写在文档里、命令散在 README 里，早晚会出现「我这儿过了」。
这里按 00-base.md 的顺序逐项跑，任何一项失败立刻退出并给出修复提示。

范围：默认只跑 D 侧（tests/contract 与 tests/ai），因为 E 的求解器测试要
numpy/scipy/highspy/ortools，那套依赖由打包方（A）统一钉版本；D 分支不该被
「还没装对方的依赖」卡住。要跑全仓用 --all（CI 上应该用 --all）。

用法：
    python scripts/gates.py            # D 侧全跑（含覆盖率）
    python scripts/gates.py --quick    # 跳过覆盖率（改代码时用，几秒）
    python scripts/gates.py --all      # 全仓测试（需要 E 的依赖）
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

D_TESTS = ["tests/contract", "tests/ai"]
D_COVERAGE = ["mathagent.ai", "mathagent.services"]
D_CODE = ["mathagent/ai", "mathagent/services"]
LINT_PATHS = [*D_CODE, "tests/contract", "tests/ai", "scripts", "tools"]

CHECKS: list[tuple[str, list[str], str]] = [
    ("ruff check", ["ruff", "check", *LINT_PATHS], "先 ruff check --fix"),
    (
        "ruff format",
        ["ruff", "format", "--check", *LINT_PATHS],
        "先 ruff format mathagent tests tools",
    ),
    ("mypy", ["mypy", *D_CODE, "--strict"], "补类型注解，别用 type: ignore 糊过去"),
]


def coverage_checks(targets: list[str], tests: list[str]) -> list[tuple[str, list[str], str]]:
    covs = [f"--cov={name}" for name in targets]
    return [
        (
            "coverage 总行",
            ["pytest", *tests, *covs, "--cov-fail-under=80", "-q"],
            "总覆盖率要 ≥80%",
        ),
        (
            "coverage ai/",
            ["pytest", *tests, "--cov=mathagent.ai", "--cov-fail-under=90", "-q"],
            "ai/ 覆盖率要 ≥90%（角色包硬要求）",
        ),
    ]


def run(name: str, args: list[str], hint: str) -> bool:
    print(f"\n=== {name} ===", flush=True)
    done = subprocess.run([sys.executable, "-m", *args], cwd=ROOT, check=False)
    if done.returncode != 0:
        print(f"✗ {name} 未通过 —— {hint}", flush=True)
        return False
    print(f"✓ {name}", flush=True)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="跑完所有门禁")
    parser.add_argument("--quick", action="store_true", help="跳过覆盖率检查")
    parser.add_argument("--all", action="store_true", help="跑全仓测试（需要 E 的依赖）")
    args = parser.parse_args()

    tests = ["tests"] if args.all else D_TESTS
    coverage_targets = ["mathagent"] if args.all else D_COVERAGE

    checks = [*CHECKS, ("pytest", ["pytest", *tests, "-q"], "先让测试全绿")]
    if not args.quick:
        checks += coverage_checks(coverage_targets, tests)

    for name, command, hint in checks:
        if not run(name, command, hint):
            return 1
    print("\n全部门禁通过。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
