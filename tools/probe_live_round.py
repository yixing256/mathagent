"""真实模型跑一轮：一次正常流式 + 一次错误密钥。

这个脚本会**真的花钱**（一次一分钱都不到），所以不进 tests/，只在需要时手跑。
密钥从进程环境读，不写盘：

    set MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE=sk-...
    set MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE=https://api.deepseek.com
    set MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE=deepseek-flash
    .venv\\Scripts\\python tools\\probe_live_round.py
"""

from __future__ import annotations

import os
import time
from dataclasses import replace

from mathagent.ai.client import LLMClient
from mathagent.ai.errors import LLMError
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.ai.transport import Transport
from mathagent.services.api import ExplainService

RUN = {
    "run_id": "run-live-1",
    "status": "optimal",
    "objective_text": "在机时限制下让利润尽量大",
    "values": {"甲": 2, "乙": 2},
    "units": {"甲": "批", "乙": "批"},
    "objective_value": 10,
    "objective_unit": "万元",
    "constraints": [{"text": "总机时不超过 4", "slack": 0}],
}


def _env(key: str) -> dict[str, str]:
    found = {k: v for k, v in os.environ.items() if k.startswith("MATHAGENT_")}
    if key not in found and found:
        found[key] = "sk-FAKE-not-a-real-key-0000"
    return found


def _service(env: dict[str, str]) -> ExplainService:
    model = env.get("MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE", "")
    profile = replace(OPENAI_COMPATIBLE, default_model=model) if model else OPENAI_COMPATIBLE
    return ExplainService(LLMClient(profile, Transport(), env=env))


def case_ok(env: dict[str, str]) -> None:
    service = _service(env)
    started = time.monotonic()
    first: list[float] = []
    pieces: list[str] = []

    def on_delta(text: str) -> None:
        if not first:
            first.append(time.monotonic() - started)
        pieces.append(text)

    outcome = service.explain(dict(RUN), on_delta=on_delta)
    total = (time.monotonic() - started) * 1000
    ttft = first[0] * 1000 if first else -1
    print(f"正常一次      status={outcome.status} 首字节={ttft:.0f}ms 总耗时={total:.0f}ms")
    print(f"              用量={outcome.usage}")
    print(f"              回答={''.join(pieces)[:60]}…")
    print(f"              记录={outcome.record and outcome.record.get('status')}")


def case_bad_key(env: dict[str, str]) -> None:
    broken = dict(env)
    broken["MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE"] = "sk-definitely-not-valid-0000"
    service = _service(broken)
    started = time.monotonic()
    outcome = service.explain(dict(RUN), on_delta=lambda _text: None)
    total = (time.monotonic() - started) * 1000
    print(f"错误密钥      status={outcome.status} code={outcome.code} 耗时={total:.0f}ms")
    print(f"              文案={outcome.user_message}")


def main() -> int:
    env = _env("MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE")
    if not env.get("MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE"):
        print("没有密钥，跳过。先设 MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE。")
        return 2
    print(
        f"地址={env.get('MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE', '(默认)')} "
        f"模型={env.get('MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE', '(默认)')}"
    )
    print("-" * 70)
    try:
        case_ok(env)
    except LLMError as exc:
        print(f"正常一次      失败 [{exc.code.value}] {exc.user_message}")
    case_bad_key(env)
    print("-" * 70)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
