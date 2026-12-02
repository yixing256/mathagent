"""实时演示：把录制好的流按秒速慢慢吐出来，便于肉眼观察「逐段出现」的效果。

python tools/demo_live.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mathagent.ai.client import LLMClient
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.services.explain_result import ExplainService
from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning

LINE_CODES = {
    "甲 2 批，乙 2 批，目标值 10 万元。": "甲可以再做 1 批，因为机时还剩 1。",
    "机时改成 3，重新算一遍。": "乙用满了 3 批，再多就要加机时。",
}


class FakeRun:
    def __init__(self, run_id: str, line: str):
        self.run_id = run_id
        self._line = line
        self.explanations: list[dict] = []

    def summary_line(self) -> str:
        return self._line


def slow_print(text: str, pause: float = 0.28) -> None:
    print(text, end="", flush=True)
    time.sleep(pause)


def main() -> None:
    print("mathagent · 角色 D 离线演示（不联网、不读真实 Key）")
    print("=" * 52)

    svc = ExplainService(
        LLMClient(
            OPENAI_COMPATIBLE,
            transport_returning(read_fixture("openai_stream.sse")),
            FAKE_ENV,
        )
    )
    state, hint = svc.settings_state()
    print(f"设置页状态：{state} — {hint}\n")

    run = FakeRun("run-4", "甲 2 批，乙 2 批，目标值 10 万元。")
    print(f"用户问题：{run.summary_line()}")
    print("AI 回答：", end="", flush=True)
    outcome = svc.explain(run, on_delta=lambda t: slow_print(t))

    print("\n")
    print(f"收尾状态：{outcome.status}   用量：{outcome.usage}")
    print(f"run_id  ：{run.explanations[0]['run_id']}（回答挂在这条计算上）")
    print(f"发出的话：{run.explanations[0]['sent_text']}")
    print("\n同一个 run 再问一次，会存成第二条记录：")
    svc.explain(run)
    print(f"记录条数：{len(run.explanations)}")
    print("\n演示结束。")


if __name__ == "__main__":
    main()
