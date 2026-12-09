"""Anthropic 兼容协议的本地回放：真 socket、真字节，只把服务换成脚本。

工具说明：
- 起一个本机 HTTP 服务，按 Anthropic 的线上格式逐块吐 SSE；
- 用真正的 ``Transport`` 连上去（不是假 transport），验证解析器吃的是真字节；
- 四个剧本：正常、中途断流、429 + Retry-After、流中途 overloaded_error。

为什么不用假 transport：假 transport 返回的是字符串列表，拼错换行、漏掉 ``event:``
前缀、CRLF 这些线上问题它一个都发现不了。这个脚本走的是 httpx + 真 socket。

跑法（Windows，控制台先 ``chcp 65001``）::

    .venv\\Scripts\\python tools\\anthropic_replay.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Iterator
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import ChunkKind, LLMRequest, Message
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE
from mathagent.ai.transport import Transport

HOST = "127.0.0.1"


# ---------------------------------------------------------------- 剧本字节


def _event(name: str, payload: dict[str, object]) -> str:
    return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def normal_script() -> Iterator[str]:
    yield _event(
        "message_start",
        {
            "type": "message_start",
            "message": {"id": "msg_1", "model": "claude-test", "usage": {"input_tokens": 12}},
        },
    )
    yield _event(
        "content_block_start",
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    )
    for piece in ("甲", " 2 批", "、乙 2 批", "，目标值 10 万元。"):
        yield _event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": piece},
            },
        )
    yield _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    yield _event(
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"output_tokens": 18},
        },
    )
    yield _event("message_stop", {"type": "message_stop"})


def truncated_script() -> Iterator[str]:
    """说到一半服务端断线：已经说出去的半句必须留住。"""
    yield _event(
        "message_start",
        {"type": "message_start", "message": {"id": "msg_2", "usage": {"input_tokens": 8}}},
    )
    yield _event(
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "甲可以再做"},
        },
    )
    raise ConnectionAbortedError("服务端把连接掐了")


def overloaded_script() -> Iterator[str]:
    yield _event(
        "message_start",
        {"type": "message_start", "message": {"id": "msg_3", "usage": {"input_tokens": 9}}},
    )
    yield _event(
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "这次"},
        },
    )
    yield _event(
        "error", {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
    )


# ---------------------------------------------------------------- 服务端


class _Handler(BaseHTTPRequestHandler):
    script = normal_script
    status = HTTPStatus.OK
    retry_after: str | None = None

    def log_message(self, *_args: object) -> None:  # 别把请求日志刷到控制台
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        if length:
            self.rfile.read(length)
        if self.status is not HTTPStatus.OK:
            self.send_response(self.status)
            self.send_header("content-type", "application/json")
            if self.retry_after is not None:
                self.send_header("retry-after", self.retry_after)
            self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": "slow down"}}).encode())
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("content-type", "text/event-stream; charset=utf-8")
        self.send_header("cache-control", "no-cache")
        self.end_headers()
        try:
            for block in self.script():
                self.wfile.write(block.encode("utf-8"))
                self.wfile.flush()
                time.sleep(0.02)
        except ConnectionAbortedError:
            self.close_connection = True


def _serve(
    script, status: HTTPStatus = HTTPStatus.OK, retry_after: str | None = None
) -> tuple[ThreadingHTTPServer, str]:
    handler = type(
        "_Handler",
        (_Handler,),
        {"script": staticmethod(script), "status": status, "retry_after": retry_after},
    )
    server = ThreadingHTTPServer((HOST, 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    return server, f"http://{HOST}:{port}/v1"


def _client(base_url: str) -> LLMClient:
    env = {
        "MATHAGENT_LLM_BASE_URL_ANTHROPIC_COMPATIBLE": base_url,
        "MATHAGENT_LLM_API_KEY_ANTHROPIC_COMPATIBLE": "sk-ant-replay",
    }
    return LLMClient(ANTHROPIC_COMPATIBLE, Transport(), env, allow_insecure_local=True)


def _request() -> LLMRequest:
    return LLMRequest(
        messages=(Message("user", "甲 2 批，乙 2 批"),),
        model="claude-test",
        max_tokens=200,
        stream=True,
    )


# ---------------------------------------------------------------- 四个剧本


def case_normal() -> bool:
    server, base = _serve(normal_script)
    try:
        chunks = list(_client(base + "/messages").stream(_request()))
    finally:
        server.shutdown()
    text = "".join(c.text for c in chunks if c.kind is ChunkKind.TEXT_DELTA)
    kinds = [c.kind for c in chunks]
    ok = (
        text == "甲 2 批、乙 2 批，目标值 10 万元。"
        and kinds.count(ChunkKind.DONE) == 1
        and kinds.index(ChunkKind.DONE) == len(kinds) - 1
    )
    usages = [c.usage for c in chunks if c.usage]
    print(f"正常流：{text!r} DONE={kinds.count(ChunkKind.DONE)} 用量={usages}")
    print("PASS 正常流" if ok else "FAIL 正常流：文字或 DONE 不对")
    return ok


def case_truncated() -> bool:
    server, base = _serve(truncated_script)
    parts: list[str] = []
    interrupted = False
    try:
        for chunk in _client(base + "/messages").stream(_request()):
            if chunk.kind is ChunkKind.TEXT_DELTA:
                parts.append(chunk.text)
    except LLMError as error:
        interrupted = error.code is LLMErrorCode.PROTOCOL
    finally:
        server.shutdown()
    text = "".join(parts)
    ok = interrupted and text == "甲可以再做"
    print(f"断流：留下 {text!r}")
    print("PASS 断流保留半句且报告中断" if ok else "FAIL 断流状态或部分正文错误")
    return ok


def case_rate_limit() -> bool:
    server, base = _serve(lambda: iter(()), HTTPStatus.TOO_MANY_REQUESTS, retry_after="1")
    calls = 0
    try:
        client = _client(base + "/messages")
        request = _request()
        transport = client.transport
        original = transport.wait

        def counting_wait(delay: float, should_stop) -> None:
            nonlocal calls
            calls += 1
            original(min(delay, 0.05), should_stop)

        transport.wait = counting_wait  # type: ignore[method-assign]
        try:
            list(client.stream(request))
        except LLMError as exc:
            ok = exc.code is LLMErrorCode.RATE_LIMIT and exc.retry_after == 1.0 and calls == 2
            print(f"限流：code={exc.code.value} retry_after={exc.retry_after} 等了 {calls} 次")
            print("PASS 429 透传秒数且重试两次" if ok else "FAIL 429 处理不对")
            return ok
    finally:
        server.shutdown()
    print("FAIL 429 没有抛出错误")
    return False


def case_overloaded() -> bool:
    server, base = _serve(overloaded_script)
    try:
        client = _client(base + "/messages")
        request = _request()
        try:
            list(client.stream(request))
        except LLMError as exc:
            ok = exc.code is LLMErrorCode.UNKNOWN and exc.retryable
            print(f"过载：code={exc.code.value} retryable={exc.retryable}")
            print("PASS overloaded_error 可重试" if ok else "FAIL overloaded_error 映射不对")
            return ok
    finally:
        server.shutdown()
    print("FAIL overloaded_error 没有抛出错误")
    return False


def main() -> int:
    results = {
        "正常流": case_normal(),
        "断流": case_truncated(),
        "限流": case_rate_limit(),
        "过载": case_overloaded(),
    }
    print("\n" + " ".join(f"{name}={'ok' if ok else 'fail'}" for name, ok in results.items()))
    print("完成：全程本机回环，没有连任何外部服务。")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
