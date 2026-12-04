"""密钥存储：不联网也能验。用假后端跑逻辑，真后端只做只读探测。"""

from __future__ import annotations

import httpx
import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import LLMRequest, Message
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.ai.secure_store import (
    ChainStore,
    KeyringStore,
    MemoryStore,
    backend_name,
    keyring_version,
)
from mathagent.ai.transport import Transport

from tests.contract.helpers import FAKE_ENV, read_fixture


class _FakeKeyring:
    """把 Windows 凭据管理器换成字典，逻辑一模一样。"""

    def __init__(self, values: dict[tuple[str, str], str] | None = None, broken: bool = False):
        self.values = dict(values or {})
        self.broken = broken
        self.calls: list[tuple[str, str, str]] = []

    def get_password(self, service: str, account: str) -> str | None:
        self.calls.append(("get", service, account))
        if self.broken:
            raise RuntimeError("vault locked")
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, secret: str) -> None:
        self.calls.append(("set", service, account))
        if self.broken:
            raise RuntimeError("vault locked")
        self.values[(service, account)] = secret

    def delete_password(self, service: str, account: str) -> None:
        self.calls.append(("delete", service, account))
        if self.broken:
            raise RuntimeError("vault locked")
        self.values.pop((service, account), None)

    def get_keyring(self) -> object:
        return self


def request() -> LLMRequest:
    return LLMRequest(messages=(Message("user", "hi"),), model="m")


def test_memory_store_roundtrip():
    store = MemoryStore()
    store.set("openai-compatible", "sk-1")
    assert store.get("openai-compatible") == "sk-1"
    store.delete("openai-compatible")
    assert store.get("openai-compatible") is None


def test_keyring_store_roundtrip_uses_service_and_account():
    fake = _FakeKeyring()
    store = KeyringStore(keyring_module=fake)
    store.set("openai-compatible", "sk-abc")
    assert store.get("openai-compatible") == "sk-abc"
    assert ("set", "mathagent", "openai-compatible") in fake.calls
    store.delete("openai-compatible")
    assert store.get("openai-compatible") is None


def test_keyring_failure_becomes_displayable_error():
    store = KeyringStore(keyring_module=_FakeKeyring(broken=True))
    with pytest.raises(LLMError) as info:
        store.get("openai-compatible")
    assert info.value.code is LLMErrorCode.AUTH
    assert "凭据" in info.value.user_message


def test_env_wins_over_saved_key():
    env = dict(FAKE_ENV)
    env[OPENAI_COMPATIBLE.api_key_env] = "sk-from-env"
    saved = MemoryStore({"openai-compatible": "sk-from-vault"})
    transport = Transport(client=httpx.Client())
    client = LLMClient(OPENAI_COMPATIBLE, transport, env, store=saved)
    assert client.resolve()[1] == "sk-from-env"


def test_saved_key_is_used_when_env_is_empty():
    saved = MemoryStore({"openai-compatible": "sk-from-vault"})
    transport = Transport(client=httpx.Client())
    env = {OPENAI_COMPATIBLE.base_url_env: "https://example.invalid/v1"}
    client = LLMClient(OPENAI_COMPATIBLE, transport, env, store=saved)
    assert client.resolve()[1] == "sk-from-vault"


def test_missing_everywhere_is_auth_error():
    transport = Transport(client=httpx.Client())
    env = {OPENAI_COMPATIBLE.base_url_env: "https://example.invalid/v1"}
    client = LLMClient(OPENAI_COMPATIBLE, transport, env, store=MemoryStore())
    with pytest.raises(LLMError) as info:
        client.resolve()
    assert info.value.code is LLMErrorCode.AUTH
    assert "设置里填写" in info.value.user_message


def test_chain_writes_to_the_last_store_only():
    first, second = MemoryStore({"openai-compatible": "a"}), MemoryStore()
    chain = ChainStore([first, second])
    assert chain.get("openai-compatible") == "a"
    chain.set("openai-compatible", "b")
    assert second.get("openai-compatible") == "b"
    assert first.get("openai-compatible") == "a", "只是读链，不该改前面的存储"


def test_backend_name_is_readable_or_unavailable():
    name = backend_name()
    assert isinstance(name, str) and name
    assert isinstance(keyring_version(), str)


def test_client_with_store_streams_normally():
    fake = httpx.MockTransport(
        lambda req: httpx.Response(200, text=read_fixture("openai_stream.sse"))
    )
    transport = Transport(client=httpx.Client(transport=fake))
    env = {OPENAI_COMPATIBLE.base_url_env: "https://example.invalid/v1"}
    client = LLMClient(
        OPENAI_COMPATIBLE,
        transport,
        env,
        store=MemoryStore({"openai-compatible": "sk-vault"}),
    )
    assert "甲可以" in client.complete(request()).text
