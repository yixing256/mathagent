"""打包冒烟：把 D 的公共入口打进 onedir，再看它能不能真跑完一次解释。

和 `tools/pack_probe.py` 的区别：那个只验证 httpx 证书、keyring 后端这些底层件；
这个验证的是**接入层本身**——`mathagent.services.api` 被封进 exe 之后，
适配器、流式解析、记录落盘、文案是否还完整。

为了不依赖外网，脚本自己起一个本机 OpenAI 兼容的 SSE 服务，客户端走真 httpx。

跑法::

    .venv\\Scripts\\pyinstaller --noconfirm --onedir --console --name pack_smoke ^
        --paths . --distpath dist --workpath build tools\\pack_smoke.py
    .\\dist\\pack_smoke\\pack_smoke.exe

退出码 0 = 通过；非 0 时把 JSON 结果打出来，方便对照。
"""

from __future__ import annotations

import dataclasses
import json
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mathagent.ai.client import LLMClient
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.ai.transport import Transport
from mathagent.services.api import AI_API_VERSION, ExplainService

HOST = "127.0.0.1"


def _sse(payload: dict[str, object]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _script() -> list[str]:
    return [
        _sse({"id": "chatcmpl-1", "choices": [{"index": 0, "delta": {"content": "甲可以再做"}}]}),
        _sse({"id": "chatcmpl-1", "choices": [{"index": 0, "delta": {"content": " 1 批。"}}]}),
        _sse(
            {
                "id": "chatcmpl-1",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
            }
        ),
        "data: [DONE]\n\n",
    ]


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        if length:
            self.rfile.read(length)
        self.send_response(HTTPStatus.OK)
        self.send_header("content-type", "text/event-stream; charset=utf-8")
        self.end_headers()
        for block in _script():
            self.wfile.write(block.encode("utf-8"))
            self.wfile.flush()
            time.sleep(0.01)


def main() -> int:
    server = ThreadingHTTPServer((HOST, 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://{HOST}:{server.server_address[1]}/v1"

    env = {
        "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": base,
        "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE": "sk-smoke-not-a-real-key",
        "MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE": "deepseek-flash",
    }
    profile = dataclasses.replace(OPENAI_COMPATIBLE, default_model="deepseek-flash")
    client = LLMClient(profile, Transport(), env, allow_insecure_local=True)
    service = ExplainService(client)

    run: dict[str, object] = {
        "run_id": "run-smoke",
        "status": "optimal",
        "objective_text": "在机时限制下让利润最大",
        "values": {"甲": 2.0, "乙": 2.0},
        "units": {"甲": "批", "乙": "批"},
    }

    started = time.perf_counter()
    try:
        outcome = service.explain(run)
    finally:
        server.shutdown()
    elapsed_ms = round((time.perf_counter() - started) * 1000)

    records = run.get("explanations") or []
    result = {
        "api_version": AI_API_VERSION,
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "status": outcome.status,
        "code": outcome.code,
        "text": outcome.text,
        "usage": outcome.usage,
        "records": len(records),
        "elapsed_ms": elapsed_ms,
    }
    # 纯 ASCII 输出：打包后在任意代码页的控制台都不会乱码
    print(json.dumps(result, ensure_ascii=True, indent=2))

    ok = (
        outcome.status == "ok"
        and "甲可以再做" in outcome.text
        and outcome.usage.get("total") == 52
        and len(records) == 1
    )
    print("PASS packaged explain works" if ok else "FAIL packaged explain broken")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
