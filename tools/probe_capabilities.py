"""tools/probe_capabilities.py — 用真服务把能力矩阵里的「未知」测掉。

每项只发一个很小的请求（十几个 token），结论只有三种：支持、不支持、测不了。
测完把输出贴回来，我据此改 profiles.py 里的矩阵，再把结论写进角色包。

    python tools/probe_capabilities.py --protocol openai
    python tools/probe_capabilities.py --protocol openai --skip tools,json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE  # noqa: E402
from mathagent.ai.redact import mask_key  # noqa: E402

ENV_PREFIX = "MATHAGENT_LLM"


def load_env() -> dict[str, str]:
    values: dict[str, str] = {}
    path = ROOT / ".env.local"
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    values.update({k: v for k, v in os.environ.items() if k.startswith(ENV_PREFIX)})
    return values


def post(url: str, key: str, payload: dict) -> tuple[int, dict]:
    with httpx.Client(timeout=60.0) as client:
        done = client.post(
            url,
            headers={"Authorization": f"Bearer {key}", "content-type": "application/json"},
            json=payload,
        )
    try:
        body = done.json()
    except json.JSONDecodeError:
        body = {"raw": done.text[:300]}
    return done.status_code, body


def describe(name: str, status: int, body: dict, note: str = "") -> str:
    if status != 200:
        err = body.get("error") or body
        text = json.dumps(err, ensure_ascii=False)[:160]
        return f"{name:10s} 不支持（HTTP {status}）：{text}"
    return f"{name:10s} 支持{('：' + note) if note else ''}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--protocol", choices=["openai", "anthropic"], default="openai")
    parser.add_argument("--model", default="")
    parser.add_argument("--skip", default="", help="要跳过的项，逗号分隔，如 tools,json")
    args = parser.parse_args()
    skip = {s.strip() for s in args.skip.split(",") if s.strip()}

    env = load_env()
    if not env:
        print("既没有 .env.local 也没有 MATHAGENT_* 环境变量。")
        return 2

    profile = OPENAI_COMPATIBLE if args.protocol == "openai" else ANTHROPIC_COMPATIBLE
    base = env.get(profile.base_url_env, "").rstrip("/")
    key = env.get(profile.api_key_env, "")
    model = args.model or env.get(f"{ENV_PREFIX}_MODEL_{args.protocol.upper()}_COMPATIBLE", "")
    if not base or not key:
        print("地址或 Key 缺失。")
        return 2

    if args.protocol == "openai":
        url = f"{base}/chat/completions"
    else:
        url = f"{base}/messages"
        if not url.endswith("/messages"):
            url = f"{base}/v1/messages"

    print(f"地址 {base}")
    print(f"Key  {mask_key(key)}")
    print(f"模型 {model or '(服务端默认)'}")
    print("-" * 60)

    basic = {
        "model": model,
        "messages": [{"role": "user", "content": "回答两个字：收到"}],
        "max_tokens": 20,
        "stream": True,
    }

    # 1. 流式与 usage
    status, body = post(url, key, {**basic, "stream_options": {"include_usage": True}})
    if status == 200:
        # 流式响应是文本，这里只看 HTTP 是否接受
        print(describe("stream", 200, {}, "HTTP 200，接受 stream_options"))
    else:
        print(describe("stream", status, body))

    # 2. max_tokens
    status, body = post(
        url,
        key,
        {
            "model": model,
            "messages": [{"role": "user", "content": "数到一百"}],
            "max_tokens": 5,
            "stream": False,
        },
    )
    if status == 200:
        used = (body.get("usage") or {}).get("completion_tokens")
        finish = (body.get("choices") or [{}])[0].get("finish_reason")
        print(describe("max_tokens", 200, body, f"输出 {used} tokens，finish_reason={finish}"))
    else:
        print(describe("max_tokens", status, body))

    # 3. stop
    if "stop" not in skip:
        status, body = post(
            url,
            key,
            {
                "model": model,
                "messages": [{"role": "user", "content": "依次输出 1 2 3 4 5"}],
                "max_tokens": 30,
                "stop": ["3"],
                "stream": False,
            },
        )
        if status == 200:
            text = (body.get("choices") or [{}])[0].get("message", {}).get("content", "")
            print(describe("stop", 200, body, f"在 3 处截断？{'是' if '3' not in text else '否'}"))
        else:
            print(describe("stop", status, body))

    # 4. 工具调用
    if "tools" not in skip:
        status, body = post(
            url,
            key,
            {
                "model": model,
                "messages": [{"role": "user", "content": "北京今天几度？用工具查。"}],
                "max_tokens": 64,
                "stream": False,
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "get_weather",
                            "description": "查天气",
                            "parameters": {
                                "type": "object",
                                "properties": {"city": {"type": "string"}},
                                "required": ["city"],
                            },
                        },
                    }
                ],
            },
        )
        if status == 200:
            calls = (body.get("choices") or [{}])[0].get("message", {}).get("tool_calls") or []
            print(describe("tools", 200, body, f"返回 {len(calls)} 个 tool_call"))
        else:
            print(describe("tools", status, body))

    # 5. JSON 模式
    if "json" not in skip:
        status, body = post(
            url,
            key,
            {
                "model": model,
                "messages": [
                    {"role": "user", "content": '只输出 JSON：{"ok":true}'},
                ],
                "max_tokens": 32,
                "stream": False,
                "response_format": {"type": "json_object"},
            },
        )
        if status == 200:
            text = (body.get("choices") or [{}])[0].get("message", {}).get("content", "")
            try:
                json.loads(text)
                note = "返回的是合法 JSON"
            except json.JSONDecodeError:
                note = f"返回的不是 JSON：{text[:60]}"
            print(describe("json_mode", 200, body, note))
        else:
            print(describe("json_mode", status, body))

    print("-" * 60)
    print("把上面每一行贴回来即可。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
