"""真服务联调：读本机 `.env.local`，把同一条链路指到真实模型上。

    python tools/run_live.py --protocol openai
    python tools/run_live.py --protocol anthropic --model 你的模型名

`.env.local` 只放在仓库根、已被 .gitignore 忽略，格式：

    MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE=https://...
    MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE=sk-...
    MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE=...        # 可选
    MATHAGENT_LLM_STREAM_OPTIONS=0                   # 某些国产端点不认 stream_options

脚本只打印脱敏后的信息：Key 永远只出现后四位。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mathagent.ai.client import LLMClient  # noqa: E402
from mathagent.ai.contracts import Capability  # noqa: E402
from mathagent.ai.errors import LLMError  # noqa: E402
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE  # noqa: E402
from mathagent.ai.redact import mask_key  # noqa: E402
from mathagent.ai.transport import Transport  # noqa: E402
from mathagent.services.explain_result import ExplainService  # noqa: E402


class Run:
    def __init__(self, run_id: str, line: str):
        self.run_id = run_id
        self._line = line
        self.explanations: list[dict] = []

    def summary_line(self) -> str:
        return self._line


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--protocol", choices=["openai", "anthropic"], default="openai")
    parser.add_argument("--model", default="")
    parser.add_argument("--question", default="甲 2 批、乙 2 批，目标值 10 万元；机时还剩 0。")
    parser.add_argument("--max-tokens", type=int, default=300)
    args = parser.parse_args()

    env = load_env(ROOT / ".env.local")
    # 进程环境变量优先于文件：CI 或一次性联调不需要往磁盘上写密钥
    env.update({k: v for k, v in os.environ.items() if k.startswith("MATHAGENT_")})
    if not env:
        print("既没有 .env.local 也没有 MATHAGENT_* 环境变量 —— 先配一下再跑。")
        return 2

    base = OPENAI_COMPATIBLE if args.protocol == "openai" else ANTHROPIC_COMPATIBLE
    profile = replace(
        base,
        default_model=args.model
        or env.get(f"MATHAGENT_LLM_MODEL_{args.protocol.upper()}_COMPATIBLE", ""),
    )
    if env.get("MATHAGENT_LLM_STREAM_OPTIONS", "1") == "0":
        caps = type(profile.capabilities)(dict(profile.capabilities), profile=profile.name)
        caps["usage"] = Capability.UNKNOWN
        profile = replace(profile, capabilities=caps)

    key = env.get(profile.api_key_env, "")
    print(f"协议      : {profile.protocol}")
    print(f"地址      : {env.get(profile.base_url_env, '(缺失)')}")
    print(f"Key       : {mask_key(key) if key else '(缺失)'}")
    print(f"模型      : {profile.default_model or '(未指定，服务端取默认)'}")
    print(f"能力矩阵  : usage={profile.capabilities.of('usage').value}")

    client = LLMClient(profile, Transport(), env=env)
    service = ExplainService(client)
    state, hint = service.settings_state()
    print(f"设置页状态: {state} — {hint}\n")
    if state == "not_configured":
        return 2

    # 按契约直接用字典：run_id + status 必填，objective_text 当目标描述。
    run: dict[str, object] = {
        "run_id": "live-1",
        "status": "optimal",
        "objective_text": args.question,
        "explanations": [],
    }
    print("问题      :", args.question)
    print("回答      : ", end="", flush=True)

    started = time.monotonic()
    first_at: float | None = None

    def on_delta(text: str) -> None:
        nonlocal first_at
        if first_at is None:
            first_at = time.monotonic()
        print(text, end="", flush=True)

    try:
        outcome = service.explain(run, on_delta=on_delta)
    except LLMError as exc:
        print(f"\n调用失败  : [{exc.code.value}] {exc.user_message}")
        print(f"细节(脱敏): {exc.detail[:200]}")
        return 1

    elapsed = (time.monotonic() - started) * 1000
    ttft = (first_at - started) * 1000 if first_at else -1
    print(f"\n\n状态      : {outcome.status}  首字节 {ttft:.0f} ms  总耗时 {elapsed:.0f} ms")
    if outcome.status != "ok":
        print(f"原因      : [{outcome.code}] {outcome.user_message}")
    print(f"用量      : {outcome.usage or '(服务未返回 usage)'}")
    record = run["explanations"][0]
    print(
        f"记录      : run_id={record['run_id']} "
        f"endpoint={record['endpoint']} status={record['status']}"
    )
    print(f"发给服务的话: {record['sent_text']}")
    print("\n把这几行原样发我，我据此更新能力矩阵（尤其是 usage / stream_options 是否被接受）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
