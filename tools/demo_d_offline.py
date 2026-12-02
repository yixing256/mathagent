"""离线演示：不联网、不需要 Key，用录制好的响应跑完 D 的全部路径。

python tools/demo_d_offline.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mathagent.ai.client import LLMClient
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE
from mathagent.services.explain_result import ExplainService
from tests.contract.helpers import (
    FAKE_ENV,
    read_fixture,
    transport_returning,
    transport_sequence,
)


class FakeRun:
    def __init__(self, run_id: str, line: str):
        self.run_id = run_id
        self._line = line
        self.explanations: list[dict] = []

    def summary_line(self) -> str:
        return self._line


def line(title: str) -> None:
    print(f"\n— {title} " + "—" * max(0, 40 - len(title)))


def brief(outcome) -> str:
    if outcome.status == "ok":
        return f"ok，{len(outcome.text)} 字，用量 {outcome.usage}"
    return f"{outcome.status}（{outcome.code}）：{outcome.user_message}"


def demo_settings() -> None:
    line("① 设置页三态")
    ready = ExplainService(LLMClient(OPENAI_COMPATIBLE, transport_returning(""), FAKE_ENV))
    print("  已配置    →", ready.settings_state()[0])
    empty = ExplainService(LLMClient(OPENAI_COMPATIBLE, transport_returning(""), {}))
    print("  未配置    →", empty.settings_state()[0])
    print("  提示文案  →", empty.settings_state()[1])


def demo_stream() -> None:
    line("② 流式回答（OpenAI 兼容协议）")
    transport = transport_returning(read_fixture("openai_stream.sse"))
    svc = ExplainService(LLMClient(OPENAI_COMPATIBLE, transport, FAKE_ENV))
    run = FakeRun("run-4", "甲 2 批，乙 2 批，目标值 10 万元；甲的限制还剩 0 批，乙还剩 1 批。")
    print("  问题：", run.summary_line())
    print("  回答：", end="", flush=True)
    outcome = svc.explain(run, on_delta=lambda t: print(t, end="", flush=True))
    print(f"  [{outcome.status}]")

    rec = run.explanations[0]
    line("③ 记录（按 run_id 归位）")
    print(f"  run_id     : {rec['run_id']}")
    print(f"  endpoint   : {rec['endpoint']} / prompt {rec['prompt_version']}")
    print(f"  sent_text  : {rec['sent_text'][:26]}…")
    print(f"  status     : {rec['status']}")
    print(f"  usage      : {rec['usage']}")


def demo_anthropic() -> None:
    line("④ 同一件事走 Anthropic 兼容协议")
    transport = transport_returning(read_fixture("anthropic_stream.sse"))
    svc = ExplainService(LLMClient(ANTHROPIC_COMPATIBLE, transport, FAKE_ENV))
    run = FakeRun("run-3", "机时改成 3，甲 2 批、乙 1 批，目标值 8 万元。")
    outcome = svc.explain(run)
    print("  回答：", outcome.text)
    print(
        "  记录：",
        f"endpoint={run.explanations[0]['endpoint']}",
        f"status={outcome.status}",
        f"usage={outcome.usage}",
    )


def demo_faults() -> None:
    line("⑤ 四种故障都收敛成一句话")
    auth = ExplainService(
        LLMClient(
            OPENAI_COMPATIBLE,
            transport_returning('{"error":{"type":"authentication_error"}}', status=401),
            FAKE_ENV,
        )
    )
    print("  401     →", brief(auth.explain(FakeRun("run-x", "甲 1 批"))))

    calls: list[dict] = []
    flaky = ExplainService(
        LLMClient(
            OPENAI_COMPATIBLE,
            transport_sequence(
                [
                    (429, '{"error":{"type":"rate_limit_error"}}'),
                    (200, read_fixture("openai_stream.sse")),
                ],
                calls=calls,
            ),
            FAKE_ENV,
        )
    )
    outcome = flaky.explain(FakeRun("run-5", "甲 2 批"))
    print(f"  429     → 重试后 {brief(outcome)}（共 {len(calls)} 次请求）")

    cancel = ExplainService(
        LLMClient(
            OPENAI_COMPATIBLE,
            transport_returning(read_fixture("openai_stream.sse")),
            FAKE_ENV,
        )
    )
    run = FakeRun("run-6", "甲 2 批")
    outcome = cancel.explain(run, should_stop=lambda: True)
    print(f"  取消    → {outcome.status}，记录 {len(run.explanations)} 条（已收到的半句也留着）")

    long = ExplainService(
        LLMClient(
            OPENAI_COMPATIBLE,
            transport_returning(
                (
                    '{"error":{"type":"invalid_request_error",'
                    '"message":"maximum context length exceeded"}}'
                ),
                status=400,
            ),
            FAKE_ENV,
        )
    )
    print("  超长    →", brief(long.explain(FakeRun("run-7", "甲 2 批"))))


if __name__ == "__main__":
    demo_settings()
    demo_stream()
    demo_anthropic()
    demo_faults()
    print("\n完成：全程未联网、未读取任何真实 Key。")
