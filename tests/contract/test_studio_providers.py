"""Both wire formats drive the same typed proposal, without network or OS credentials."""

import json
from dataclasses import replace

import pytest
from mathagent.ai.contracts import LLMRequest, Message
from mathagent.ai.profiles import WORKBENCH_PROFILES
from mathagent.ai.secure_store import MemoryStore
from mathagent.services import providers, script_assistant
from mathagent.services.model_script import EXAMPLES
from mathagent.services.providers import Connection, configure_provider, provider_client

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, transport_returning


def stream(text: str, protocol: str = "openai") -> str:
    if protocol == "openai":
        delta = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
        return "data: " + json.dumps(delta) + "\n\ndata: [DONE]\n"
    content = {"delta": {"type": "text_delta", "text": text}}
    return (
        "event: content_block_delta\ndata: "
        + json.dumps(content)
        + "\n\nevent: message_stop\ndata: {}\n"
    )


@pytest.mark.parametrize("profile", WORKBENCH_PROFILES, ids=lambda p: p.name)
def test_studio_contract(monkeypatch, profile):
    monkeypatch.setattr(providers, "default_env", lambda: {})
    address = FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"]
    config = Connection(profile.name, address, profile.default_model or "custom")
    assert not profile.capabilities.missing_dimensions()
    vault = MemoryStore()
    configure_provider(config, FAKE_KEY, False, lambda: False, vault)
    client = provider_client(config, vault)
    source = list(EXAMPLES.values())[2]
    calls = []
    client.transport = transport_returning(
        stream(json.dumps({"model": source}), profile.protocol), calls=calls
    )
    monkeypatch.setattr(script_assistant, "provider_client", lambda _: client)
    draft, snapshot = script_assistant.generate_script(config, "调整车数", source, lambda: False)
    assert draft.source == source and snapshot["provider"] == profile.name
    payload = json.loads(calls[0]["body"])
    assert payload["model"] == config.model and payload["stream"]
    assert payload["max_tokens"] > 0
    assert ("system" in payload) == (profile.protocol == "anthropic")
    assert not {"tools", "response_format", "thinking"} & payload.keys()
    assert calls[0]["url"].endswith(
        "/messages" if profile.protocol == "anthropic" else "/chat/completions"
    )
    assert FAKE_KEY not in str(snapshot) and FAKE_KEY not in str(payload)
    assert not providers.inspect_provider(
        Connection(config.name, address + "/other", config.model), vault
    ).configured
    client.transport = transport_returning(stream("OK", profile.protocol))
    monkeypatch.setattr(providers, "provider_client", lambda *_: client)
    assert configure_provider(config, "", True, lambda: False, vault) == config


def test_bad_proposals_and_configuration(monkeypatch):
    monkeypatch.setattr(providers, "default_env", lambda: {})
    address = FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"]
    config = Connection("qwen", address, "qwen-plus")
    vault = MemoryStore({config.account: FAKE_KEY})
    client = provider_client(config, vault)
    monkeypatch.setattr(script_assistant, "provider_client", lambda _: client)
    for action in ({"question": "补充边界"}, {"model": "invalid"}, {"code": "pass"}):
        client.transport = transport_returning(stream(json.dumps(action)))
        with pytest.raises(ValueError):
            script_assistant.generate_script(config, "优化", "", lambda: False)
    for bad in ("", "http://example.invalid", address + "?key=abc", address + "#fragment"):
        with pytest.raises(ValueError):
            configure_provider(Connection("qwen", bad, "m"), "", False, lambda: False, vault)
    with pytest.raises(ValueError, match="密钥"):
        configure_provider(config, "", False, lambda: False, MemoryStore())


@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
def test_custom_provider_routing(monkeypatch, protocol):
    root = FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"].removesuffix("/v1")
    suffix = "/v1/messages" if protocol == "anthropic" else "/v1/chat/completions"
    monkeypatch.setattr(providers, "default_env", lambda: dict(FAKE_ENV))
    for path in ("", "/v1", suffix):
        connection = Connection(
            "custom-" + "0" * 32, root + path, "custom-model", "实验室", protocol
        )
        store = MemoryStore({connection.account: FAKE_KEY})
        client = provider_client(connection, store)
        calls = []
        client.transport = transport_returning(stream("OK", protocol), calls=calls)
        request = LLMRequest(messages=(Message("user", "OK"),), model=connection.model)
        assert client.complete(request).text == "OK"
        assert calls[0]["url"] == root + suffix
        assert client.profile.protocol == protocol
        assert not providers.inspect_provider(
            replace(connection, name="custom-" + "1" * 32), store
        ).configured


def test_catalog_is_a_form_default_only(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(providers, "default_env", lambda: {})
    folder = tmp_path / "MathAgent" / "official"
    folder.mkdir(parents=True)
    url = FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"].removesuffix("/v1") + "/anthropic"
    (folder / "provider-presets.json").write_text(
        json.dumps({"qwen-anthropic": url}), encoding="utf-8"
    )
    store = MemoryStore()
    empty = Connection("qwen-anthropic")
    loaded = providers.inspect_provider(empty, store)
    assert loaded.connection.address == url and loaded.connection.model == "qwen-plus"
    with pytest.raises(ValueError, match="供应商设置"):
        provider_client(empty, store)
    saved = replace(empty, address=url + "/v1", model="previous")
    assert providers.inspect_provider(saved, store).connection == saved
    connection = loaded.connection
    configure_provider(connection, FAKE_KEY, False, lambda: False, store)
    client = provider_client(connection, store)
    calls = []
    client.transport = transport_returning(stream("OK", "anthropic"), calls=calls)
    client.complete(LLMRequest(messages=(Message("user", "OK"),), model=connection.model))
    assert calls[0]["url"] == url + "/v1/messages"
