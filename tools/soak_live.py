"""真机对抗测试：把「用户真会遇到的情况」挨个打一遍，只打模型服务那条线。

需要环境变量 MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE 与
MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE。没有就整段跳过，不报错。

它不做断言式的单元测试，而是打印每个场景的真实结果，供人看。
"""

from __future__ import annotations

import dataclasses
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from mathagent.ai.client import LLMClient
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.ai.transport import Transport
from mathagent.services.explain_result import ExplainService, summary_line

ENV_KEYS = (
    "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE",
    "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE",
    "MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE",
)


def run_dict(run_id: str, n: int = 2, objective: str = "最大化利润") -> dict[str, Any]:
    return {
        "run_id": run_id,
        "objective": objective,
        "status": "optimal",
        "variables": [{"name": f"x{i}", "value": i, "unit": "批"} for i in range(n)],
        "objective_value": n * 5,
        "objective_unit": "万元",
        "constraints": [{"text": "机时 ≤ 4", "slack": 0}],
    }


def make_service(env: dict[str, str]) -> ExplainService:
    model = env.get("MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE", "").strip()
    profile = (
        dataclasses.replace(OPENAI_COMPATIBLE, default_model=model) if model else OPENAI_COMPATIBLE
    )
    client = LLMClient(profile, Transport(), env)
    return ExplainService(client)


def show(name: str, outcome: Any, seconds: float) -> None:
    text = outcome.text.replace("\n", " ")
    print(f"\n[{name}] {outcome.status} {outcome.code or '-'} {seconds:.2f}s")
    if outcome.user_message:
        print(f"  提示：{outcome.user_message}")
    if text:
        print(f"  正文：{text[:120]}{'…' if len(text) > 120 else ''}")
    if outcome.usage:
        print(f"  用量：{outcome.usage}")


def main() -> int:
    env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ}
    missing = [k for k in ENV_KEYS if k not in env]
    if missing:
        print("跳过：缺环境变量", "、".join(missing))
        return 0

    svc = make_service(env)
    status, hint = svc.settings_state()
    print(f"设置页状态：{status} · {hint}")

    cases: list[tuple[str, dict[str, Any]]] = [
        ("普通结果", run_dict("run-1")),
        ("三十个变量", run_dict("run-2", n=30)),
        ("无变量", {"run_id": "run-3", "objective": "判断可行性", "status": "infeasible"}),
        ("数据不全", {"objective": "最大化利润"}),
    ]
    for name, item in cases:
        started = time.perf_counter()
        outcome = svc.explain(item)
        show(name, outcome, time.perf_counter() - started)
        if outcome.record and item.get("explanations"):
            count = len(item["explanations"])
            chars = len(outcome.record["sent_text"])
            print(f"  记录：{count} 条，sent_text {chars} 字")

    print("\n--- 空正文：把上限压到 5 个 token ---")
    svc_tight = make_service(env)
    tight = run_dict("run-4")
    req = svc_tight.build_request(tight, max_tokens=5)
    started = time.perf_counter()
    outcome = svc_tight.explain(tight, request=req)
    show("max_tokens=5", outcome, time.perf_counter() - started)

    print("\n--- 错误密钥 ---")
    bad_env = dict(env)
    bad_env["MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE"] = "sk-not-a-real-key"
    started = time.perf_counter()
    outcome = make_service(bad_env).explain(run_dict("run-5"))
    show("错误密钥", outcome, time.perf_counter() - started)

    print("\n--- 错误地址 ---")
    bad_url = dict(env)
    bad_url["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"] = "https://example.invalid"
    started = time.perf_counter()
    outcome = make_service(bad_url).explain(run_dict("run-6"))
    show("错误地址", outcome, time.perf_counter() - started)

    print("\n--- 取消 ---")
    started = time.perf_counter()
    outcome = svc.explain(run_dict("run-7"), should_stop=lambda: True)
    show("立刻取消", outcome, time.perf_counter() - started)

    print("\n--- 三条并发 ---")
    items = [run_dict(f"run-c{i}") for i in range(3)]
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(svc.explain, items))
    elapsed = time.perf_counter() - started
    print(f"状态：{[r.status for r in results]}，总耗时 {elapsed:.2f}s")
    print(f"各自记录条数：{[len(i['explanations']) for i in items]}")

    print("\n--- 摘要样例（可变长）---")
    print("  ", summary_line(run_dict("run-8", n=30))[:200], "…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
