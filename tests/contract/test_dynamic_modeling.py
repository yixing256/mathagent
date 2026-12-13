"""Wire-level replay for dynamic modeling, including a non-template plant."""

from __future__ import annotations

import json
import math
from dataclasses import replace
from typing import Any

import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import Capability
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE, ProviderProfile
from mathagent.services import dynamic_modeling
from mathagent.solvers.time_domain import simulate

from tests.contract.helpers import FAKE_ENV, profile_with, transport_returning
from tests.contract.test_modeling_actions import tool_response

SENTENCE = (
    "模拟一台电压滤波器，方程 dx/dt=-2x+0.75u，输出 y=x+0.4。初态 x=0，"
    "施加恒定开环输入 3，控制范围 [0,4]，输出参考 1.5，采样 0.05 秒，共 60 步。"
)
DOCUMENT = {
    "a": [[-2.0]],
    "b": [0.75],
    "c": [1.0],
    "x0": [0.0],
    "output_bias": 0.4,
    "target": 1.5,
    "dt": 0.05,
    "steps": 60,
    "limits": [0.0, 4.0],
    "mode": "step",
    "parameters": [3.0],
}


def _anthropic_response(name: str, arguments: dict[str, Any]) -> str:
    encoded = json.dumps(arguments, ensure_ascii=False)
    split = len(encoded) // 2
    events = [
        ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_stop", {"index": 0}),
        ("content_block_start", {"index": 1, "content_block": {"type": "tool_use", "name": name}}),
        (
            "content_block_delta",
            {"index": 1, "delta": {"type": "input_json_delta", "partial_json": encoded[:split]}},
        ),
        (
            "content_block_delta",
            {"index": 1, "delta": {"type": "input_json_delta", "partial_json": encoded[split:]}},
        ),
        ("content_block_stop", {"index": 1}),
        ("message_delta", {"delta": {"stop_reason": "tool_use"}}),
        ("message_stop", {}),
    ]
    return "".join(f"event: {event}\ndata: {json.dumps(data)}\n\n" for event, data in events)


def _install(
    monkeypatch: pytest.MonkeyPatch, profile: ProviderProfile, response: str
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    client = LLMClient(
        replace(profile, default_model="replay-model"),
        transport_returning(response, calls=calls),
        FAKE_ENV,
    )
    monkeypatch.setattr(dynamic_modeling, "build_client", lambda protocol, model, *, store: client)
    return calls


@pytest.mark.parametrize("profile", [OPENAI_COMPATIBLE, ANTHROPIC_COMPATIBLE])
def test_wire_contract_to_real_simulation(
    monkeypatch: pytest.MonkeyPatch, profile: ProviderProfile
):
    is_openai = profile.protocol == "openai"
    build = tool_response if is_openai else _anthropic_response
    replay = profile_with(profile, tools=Capability.SUPPORTED)
    calls = _install(monkeypatch, replay, build("make_dynamic_model", DOCUMENT))
    dynamic, snapshot = dynamic_modeling.propose_dynamic(
        SENTENCE, should_stop=lambda: False, protocol=profile.protocol
    )
    assert len(calls) == 1
    wire = json.loads(calls[0]["body"])
    tools = {
        t["function"]["name"] if is_openai else t["name"]: t["function"]["parameters"]
        if is_openai
        else t["input_schema"]
        for t in wire["tools"]
    }
    assert set(tools) == {"make_dynamic_model", "request_details", "decline_model"}
    schema = tools["make_dynamic_model"]
    assert set(schema["required"]) == DOCUMENT.keys()
    assert not schema["additionalProperties"]
    assert snapshot["action"] == DOCUMENT
    assert snapshot["sentence"] == SENTENCE and snapshot["provider"] == profile.name
    assert snapshot["revision_id"] and snapshot["parent_revision_id"] is None
    trajectory = simulate(dynamic)
    assert trajectory.output[-1] == pytest.approx(0.4 + 1.125 * (1 - math.exp(-6)))


@pytest.mark.parametrize("profile", [OPENAI_COMPATIBLE, ANTHROPIC_COMPATIBLE])
def test_unknown_tool_capability_stops_before_send(monkeypatch: pytest.MonkeyPatch, profile):
    calls = _install(monkeypatch, profile, "")
    with pytest.raises(ValueError, match="工具"):
        dynamic_modeling.propose_dynamic(SENTENCE, should_stop=lambda: False)
    assert calls == []


@pytest.mark.parametrize(
    ("name", "arguments", "match"),
    [
        ("request_details", {"reason": "请提供电感值"}, "需要补充信息"),
        ("decline_model", {"reason": "三输入电网"}, "超出建模范围"),
        ("decline_model", {"reason": ""}, "原因"),
        ("request_details", {"reason": "缺少模型", "code": ""}, "原因"),
        ("render_window", {}, "未注册"),
        ("make_dynamic_model", {**DOCUMENT, "code": "pass"}, "字段"),
        ("make_dynamic_model", {**DOCUMENT, "x0": [1, 2]}, "初态"),
        ("make_dynamic_model", {**DOCUMENT, "dt": 10**400}, "有限"),
    ],
)
def test_invalid_or_deferred_proposals(monkeypatch, name, arguments, match):
    _install(
        monkeypatch,
        profile_with(OPENAI_COMPATIBLE, tools=Capability.SUPPORTED),
        tool_response(name, arguments),
    )
    with pytest.raises(ValueError, match=match):
        dynamic_modeling.propose_dynamic(SENTENCE, should_stop=lambda: False)


def test_rejects_truncated_action_and_honors_cancel(monkeypatch):
    wire = tool_response("make_dynamic_model", DOCUMENT).replace(
        '"finish_reason": "tool_calls"', '"finish_reason": "length"'
    )
    calls = _install(monkeypatch, profile_with(OPENAI_COMPATIBLE, tools=Capability.SUPPORTED), wire)
    with pytest.raises(ValueError, match="取消"):
        dynamic_modeling.propose_dynamic(SENTENCE, should_stop=lambda: True)
    assert calls == []
    with pytest.raises(ValueError, match="完整"):
        dynamic_modeling.propose_dynamic(SENTENCE, should_stop=lambda: False)
