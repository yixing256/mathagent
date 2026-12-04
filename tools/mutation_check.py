"""变异自检：把关键逻辑故意改坏，看测试会不会报警。

报警了，说明这条测试是真的在守；没报警，说明那条测试形同虚设。
只在临时副本里动刀，仓库本身一个字节都不改。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
if not PY.exists():  # 非 Windows 或没建 venv 时退回当前解释器
    PY = Path(sys.executable)

MUTATIONS = [
    (
        "去掉流结束的 DONE 去重",
        "mathagent/ai/openai_adapter.py",
        "                if finished:\n                    continue",
        "                if False:\n                    continue",
    ),
    (
        "让未知能力被放行",
        "mathagent/ai/capability.py",
        "if state is Capability.SUPPORTED:",
        "if state is not Capability.UNSUPPORTED:",
    ),
    (
        "把 429 的重试关掉",
        "mathagent/ai/errors.py",
        "_RETRYABLE = {LLMErrorCode.RATE_LIMIT, LLMErrorCode.NETWORK}",
        "_RETRYABLE = {LLMErrorCode.NETWORK}",
    ),
    (
        "截断时的空回答提示改成通用话术",
        "mathagent/services/explain_result.py",
        "if finish is FinishReason.LENGTH:",
        "if False:",
    ),
]


def run_suite(where: Path) -> tuple[int, str]:
    proc = subprocess.run(
        [str(PY), "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider"],
        cwd=where,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    tail = (proc.stdout or proc.stderr).strip().splitlines()
    return proc.returncode, tail[-1] if tail else "(无输出)"


def main() -> int:
    print("基线：", run_suite(ROOT)[1])
    survivors: list[str] = []
    for name, rel, old, new in MUTATIONS:
        with tempfile.TemporaryDirectory(prefix="mathagent-mut-") as tmp:
            dest = Path(tmp) / "repo"
            shutil.copytree(
                ROOT,
                dest,
                ignore=shutil.ignore_patterns(
                    ".venv", "build", "dist", "__pycache__", ".git", "*.spec", "htmlcov"
                ),
            )
            target = dest / rel
            text = target.read_text(encoding="utf-8")
            if old not in text:
                print(f"跳过（没找到锚点）：{name}")
                continue
            target.write_text(text.replace(old, new, 1), encoding="utf-8")
            code, tail = run_suite(dest)
            caught = code != 0
            print(f"{'抓住' if caught else '漏掉'}：{name} → {tail}")
            if not caught:
                survivors.append(name)
    if survivors:
        print("\n有测试没守住的改动：", "、".join(survivors))
        return 1
    print("\n四刀全被抓住。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
