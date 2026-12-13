"""从建模服务到协议传输的离线契约。所有响应均为测试回放。"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE, ProviderProfile
from mathagent.services import modeling

from tests.contract.helpers import FAKE_ENV, transport_returning


def tool_response(name: str, arguments: dict[str, Any]) -> str:
    encoded = json.dumps(arguments, ensure_ascii=False)
    midpoint = len(encoded) // 2
    first = {"index": 0, "function": {"name": name, "arguments": encoded[:midpoint]}}
    second = {"index": 0, "function": {"arguments": encoded[midpoint:]}}
    choices = [
        {"delta": {"tool_calls": [first]}},
        {"delta": {"tool_calls": [second]}},
        {"delta": {}, "finish_reason": "tool_calls"},
    ]
    frames = ["data: " + json.dumps({"choices": [choice]}) for choice in choices]
    return "\n\n".join([*frames, "data: [DONE]", ""])


def install_client(
    monkeypatch: pytest.MonkeyPatch, profile: ProviderProfile, model: str, response: str
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    client = LLMClient(
        replace(profile, default_model=model), transport_returning(response, calls=calls), FAKE_ENV
    )
    monkeypatch.setattr(modeling, "build_client", lambda protocol, model, *, store: client)
    return calls


def test_modeling_service_submits_schema_and_assembles_split_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    action = {
        "variables": [{"id": "x", "unit": "件", "lower": 0, "upper": None}],
        "objective": {"direction": "max", "coefficients": {"x": 2}, "unit": "元", "constant": 0},
        "constraints": [
            {"id": "cap", "coefficients": {"x": 1}, "sense": "<=", "rhs": 4, "unit": "件"}
        ],
    }
    calls = install_client(
        monkeypatch, OPENAI_COMPATIBLE, "deepseek-flash", tool_response("make_linear_model", action)
    )
    sentence = "可分割物品最多发四件，每件收入两元，求最大收入。"
    proposal = modeling.propose_model(sentence, should_stop=lambda: False)
    assert proposal.request.objective == pytest.approx((2,))
    assert proposal.request.rhs == pytest.approx((4,))
    assert len(calls) == 1
    payload = json.loads(calls[0]["body"])
    assert any(sentence in message["content"] for message in payload["messages"])
    tools = {tool["function"]["name"]: tool["function"]["parameters"] for tool in payload["tools"]}
    assert set(tools) == {"make_linear_model", "request_details", "decline_model"}
    assert set(tools["make_linear_model"]["required"]) == {"variables", "objective", "constraints"}


@pytest.mark.parametrize(
    ("name", "reason"),
    [("request_details", "请补充每单位收益"), ("decline_model", "当前范围仅支持连续线性模型")],
)
def test_modeling_clarification_or_refusal_reaches_caller_without_a_model(
    monkeypatch: pytest.MonkeyPatch, name: str, reason: str
) -> None:
    calls = install_client(
        monkeypatch, OPENAI_COMPATIBLE, "deepseek-flash", tool_response(name, {"reason": reason})
    )
    with pytest.raises(ValueError, match=reason):
        modeling.propose_model("处理这份物资", should_stop=lambda: False)
    assert len(calls) == 1


@pytest.mark.parametrize("profile", [OPENAI_COMPATIBLE, ANTHROPIC_COMPATIBLE])
def test_unverified_modeling_tools_refused_before_send(
    monkeypatch: pytest.MonkeyPatch, profile: ProviderProfile
) -> None:
    calls = install_client(monkeypatch, profile, "unverified", "")
    with pytest.raises(ValueError, match="工具"):
        modeling.propose_model("最大化收入", protocol=profile.protocol, should_stop=lambda: False)
    assert calls == []
