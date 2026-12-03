"""回归：同一个 LLMClient 被多线程共用（B 的默认用法：解释跑在工作线程里）。

钉住三件事：各线程的回答不串、一个线程取消不打扰另一个、取消过的 client 还能继续用。
不需要真网络：MockTransport 直接回 SSE。
"""

from __future__ import annotations

import dataclasses
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import LLMRequest, Message
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.ai.transport import Transport
from mathagent.services.explain_result import ExplainService, summary_line

from tests.contract.helpers import FAKE_ENV


def profile_with_model() -> Any:
    return dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model")


def _reply(text: str) -> str:
    return (
        f'data: {{"choices":[{{"delta":{{"content":"回{text}"}}}}]}}\n\n'
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
        "data: [DONE]\n\n"
    )


def recording_transport(delay: float = 0.0) -> tuple[Transport, list[str]]:
    """按请求里的用户话回一段 SSE，并记下真正发出去的每句话。"""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        text = body["messages"][-1]["content"]
        seen.append(text)
        if delay:
            threading.Event().wait(delay)
        return httpx.Response(
            200,
            content=_reply(text).encode("utf-8"),
            headers={"content-type": "text/event-stream"},
        )

    return Transport(client=httpx.Client(transport=httpx.MockTransport(handler))), seen


def req(text: str) -> LLMRequest:
    return LLMRequest(messages=(Message("user", text),), model="test-model")


def test_six_threads_share_one_client_without_mixing_answers() -> None:
    transport, seen = recording_transport(delay=0.01)
    client = LLMClient(profile_with_model(), transport, FAKE_ENV)
    names = [f"题{i}" for i in range(6)]
    barrier = threading.Barrier(len(names))

    def ask(name: str) -> str:
        barrier.wait(timeout=10)
        return client.complete(req(name)).text

    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        answers = list(pool.map(ask, names))

    assert answers == [f"回{n}" for n in names], "每个线程必须拿回自己那句回答"
    assert sorted(seen) == sorted(names), "六次请求都真的发出去了"


def test_cancel_in_one_thread_does_not_disturb_another() -> None:
    transport, _ = recording_transport(delay=0.02)
    client = LLMClient(profile_with_model(), transport, FAKE_ENV)
    svc = ExplainService(client)
    run = {"run_id": "run-1", "objective_text": "最大化利润", "status": "optimal"}
    barrier = threading.Barrier(2)
    checks = {"n": 0}
    lock = threading.Lock()

    def should_stop() -> bool:
        # 进入请求算一次、每读一行算一次：放过正文第一行，后面就喊停。
        with lock:
            checks["n"] += 1
            return checks["n"] > 2

    def canceled() -> tuple[str, str]:
        barrier.wait(timeout=10)
        outcome = svc.explain(run, should_stop=should_stop)
        return outcome.status, outcome.text

    def finished() -> str:
        barrier.wait(timeout=10)
        return client.complete(req("乙")).text

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(canceled)
        other = pool.submit(finished)
        status, text = one.result(timeout=30)
        assert other.result(timeout=30) == "回乙", "旁边那个线程不该被取消波及"
        assert (status, text) == (
            "canceled",
            "回" + summary_line(run),
        ), "取消时已经收到的半句要留下"

    # 取消过之后，同一个 client 还能接着用。
    assert client.complete(req("丙")).text == "回丙"


def test_client_is_usable_after_a_cancel_before_send() -> None:
    transport, seen = recording_transport()
    client = LLMClient(profile_with_model(), transport, FAKE_ENV)
    with pytest.raises(LLMError) as info:
        list(client.stream(req("甲"), should_stop=lambda: True))
    assert info.value.code is LLMErrorCode.CANCELED
    assert seen == [], "还没发请求就先取消，不该真的发出去"
    assert client.complete(req("乙")).text == "回乙"
