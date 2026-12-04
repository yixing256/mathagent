"""契约测试共用的小工具：从录制文件造一个 httpx MockTransport。
CI 里不联网、不读真实 Key：地址用 example.invalid，Key 用明显的假值。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from pathlib import Path

import httpx
from mathagent.ai.capability import Capabilities
from mathagent.ai.contracts import Capability
from mathagent.ai.profiles import ProviderProfile
from mathagent.ai.transport import Transport

FIXTURES = Path(__file__).parent / "fixtures"
FAKE_KEY = "sk-test-0123456789abcdef"
FAKE_ENV = {
    "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE": FAKE_KEY,
    "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "https://example.invalid/v1",
    "MATHAGENT_LLM_API_KEY_ANTHROPIC_COMPATIBLE": FAKE_KEY,
    "MATHAGENT_LLM_BASE_URL_ANTHROPIC_COMPATIBLE": "https://example.invalid",
}


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def transport_returning(
    body: str | bytes,
    status: int = 200,
    content_type: str = "text/event-stream",
    calls: list[dict] | None = None,
    headers: dict[str, str] | None = None,
) -> Transport:
    data = body.encode("utf-8") if isinstance(body, str) else body

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append({"url": str(request.url), "body": request.content})
        merged = {"content-type": content_type, **(headers or {})}
        return httpx.Response(status, content=data, headers=merged)

    return Transport(client=httpx.Client(transport=httpx.MockTransport(handler)))


def transport_sequence(bodies: list[tuple[int, str]], calls: list[dict] | None = None) -> Transport:
    """依次返回若干响应，用来测重试。"""
    queue = list(bodies)

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append({"url": str(request.url), "body": request.content})
        status, body = queue.pop(0)
        return httpx.Response(
            status,
            content=body.encode("utf-8"),
            headers={"content-type": "application/json"},
        )

    return Transport(client=httpx.Client(transport=httpx.MockTransport(handler)))


def profile_with(profile: ProviderProfile, **dims: Capability) -> ProviderProfile:
    """拿一个真实档位，只改指定的能力位（保持其余维度不变，避免 require 连锁炸）。"""
    merged = {**dict(profile.capabilities), **{k: v for k, v in dims.items()}}
    caps = Capabilities(merged, profile=profile.name)
    return dataclasses.replace(profile, capabilities=caps)


def headers_seen(
    transport: Transport, profile: ProviderProfile, env: Mapping[str, str] | None = None
) -> dict:
    """跑一次请求，返回真正发出去的请求头（断言 Key 的放置方式）。"""
    from mathagent.ai.client import LLMClient
    from mathagent.ai.contracts import LLMRequest, Message

    captured: dict = {}
    original = transport._client

    class Spy:
        def __init__(self, inner):
            self._inner = inner

        def stream(self, method, url, headers=None, json=None, timeout=None):
            captured["headers"] = dict(headers or {})
            captured["url"] = url
            captured["json"] = json
            return self._inner.stream(method, url, headers=headers, json=json, timeout=timeout)

    transport.client = Spy(original)  # type: ignore[assignment]
    client = LLMClient(profile, transport, env or FAKE_ENV)
    list(client.stream(LLMRequest(messages=(Message("user", "hi"),), model="m")))
    return captured
