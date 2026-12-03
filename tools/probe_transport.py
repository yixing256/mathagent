"""用真实 socket 走一遍传输层的四条路径。

契约测试里用的都是假 transport，好处是快、离线；代价是 httpx 那一层
（DNS 失败、连接被拒、真实 401、真实 429 的 Retry-After）从来没被真跑过。
这个脚本专门补这块：不打真实模型、不需要真密钥，跑完把结果贴进
docs/d-transport-live.md。

    .venv\\Scripts\\python tools/probe_transport.py
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import LLMRequest, Message
from mathagent.ai.errors import LLMError
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.ai.transport import Transport

REQUEST = LLMRequest(
    model="probe-model",
    messages=(Message(role="user", text="说一句话"),),
    stream=True,
)
FAKE_KEY = "sk-FAKE-not-a-real-key-0000"


def _client(base_url: str, *, allow_local: bool = False) -> LLMClient:
    env = {
        "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": base_url,
        "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE": FAKE_KEY,
    }
    return LLMClient(
        OPENAI_COMPATIBLE,
        Transport(),
        env=env,
        allow_insecure_local=allow_local,
    )


def _drain(client: LLMClient, request: LLMRequest = REQUEST) -> str:
    return "".join(chunk.text for chunk in client.stream(request) if chunk.kind == "text_delta")


def _report(name: str, started: float, outcome: str, detail: str) -> None:
    print(f"{name:<20} {outcome:<10} {time.monotonic() - started:5.2f}s  {detail}")


def _try(name: str, base_url: str, *, allow_local: bool = False) -> None:
    started = time.monotonic()
    try:
        text = _drain(_client(base_url, allow_local=allow_local))
        _report(name, started, "意外成功", f"回答={text!r}")
    except LLMError as exc:
        _report(
            name,
            started,
            exc.code.value,
            f"retryable={exc.retryable} msg={exc.user_message}",
        )


class _Flaky(BaseHTTPRequestHandler):
    """第一次 429 并要 1 秒后再来，第二次正常吐两段字。"""

    hits = 0

    def do_POST(self) -> None:
        type(self).hits += 1
        length = int(self.headers.get("content-length") or 0)
        self.rfile.read(length)
        if type(self).hits == 1:
            body = b'{"error":{"message":"slow down","type":"rate_limit_error"}}'
            self.send_response(429)
            self.send_header("content-type", "application/json")
            self.send_header("retry-after", "1")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for piece in ("甲可以", "再做 1 批。"):
            self._event({"delta": {"content": piece}, "finish_reason": None, "index": 0})
        self._event({"delta": {}, "finish_reason": "stop", "index": 0})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def _event(self, choice: dict[str, object]) -> None:
        line = json.dumps({"choices": [choice]}, ensure_ascii=False)
        self.wfile.write(f"data: {line}\n\n".encode())
        self.wfile.flush()

    def log_message(self, *args: object) -> None:  # 别把访问日志糊到屏幕上
        return


def case_local_retry() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Flaky)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    started = time.monotonic()
    try:
        text = _drain(_client(f"http://127.0.0.1:{port}", allow_local=True))
        ok = text == "甲可以再做 1 批。"
        _report(
            "本地 429 + 重试",
            started,
            "ok" if ok else "内容不对",
            f"{_Flaky.hits} 次请求，回答={text!r}",
        )
    except LLMError as exc:
        _report("本地 429 + 重试", started, exc.code.value, f"msg={exc.user_message}")
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    print("真实 socket 传输层探针（不读真实密钥、不打真实模型）")
    print("-" * 78)
    _try("域名不存在", "https://no-such-host-xyz.invalid")
    _try("端口不通", "https://api.deepseek.com:9")
    _try("真 401（假密钥）", "https://api.deepseek.com")
    case_local_retry()
    print("-" * 78)
    print("说明：401 这条是真实服务拒的；429 那条是本地服务按剧本回的。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
