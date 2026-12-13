from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest
from mathagent.ai.contracts import FinishReason, LLMResponse
from mathagent.core.contracts import JsonObject
from mathagent.core.model_actions import linear_model_action
from mathagent.services import modeling
from mathagent.services.model_codec import encode_model
from mathagent.services.solve_service import build_problem, run_solve
from scipy import sparse


def action() -> JsonObject:
    return {
        "variables": [
            {"id": "草甸", "unit": "亩", "lower": 1.5, "upper": 8},
            {"id": "湿地", "unit": "亩", "lower": 0, "upper": None},
        ],
        "objective": {
            "direction": "min",
            "coefficients": {"湿地": 5, "草甸": 2},
            "constant": 4,
            "unit": "万元",
        },
        "constraints": [
            {
                "id": "面积",
                "sense": "=",
                "coefficients": {"草甸": 1, "湿地": 1},
                "rhs": 10,
                "unit": "亩",
            },
            {"id": "湿地底线", "sense": ">=", "coefficients": {"湿地": 1}, "rhs": 4, "unit": "亩"},
        ],
    }


def provider(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    raw: str,
    finish: FinishReason = FinishReason.TOOL_CALLS,
) -> Mock:
    client = Mock()
    client.profile.default_model = "tested-model"
    client.complete.return_value = LLMResponse(
        tool_calls=[{"name": name, "arguments": raw}],
        finish_reason=finish,
        provider="contract",
        model="tested-model",
    )
    monkeypatch.setattr(modeling, "build_client", Mock(return_value=client))
    return client


def test_proposal_persists_action_and_rebuilds_identical_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = action()
    client = provider(monkeypatch, "make_linear_model", json.dumps(data, ensure_ascii=False))
    sentence = (
        "草甸和湿地共十亩，每亩成本二、五万元，湿地至少四亩，"
        "草甸在一点五至八亩，固定成本四万元，求最低成本。"
    )
    proposal = modeling.propose_model(sentence, should_stop=lambda: False)
    assert proposal.snapshot["sentence"] == sentence
    assert proposal.snapshot["parent_revision_id"] is None
    assert proposal.snapshot["action"] == data
    assert proposal.snapshot["provider"] == "contract"
    assert proposal.snapshot["model"] == client.profile.default_model
    assert str(proposal.snapshot["revision_id"]).startswith("rev-")
    original = run_solve(proposal.request)
    assert original.values == pytest.approx({"草甸": 6, "湿地": 4})
    assert original.objective == pytest.approx(36)
    assert original.objective_unit == "万元"
    stored = encode_model(build_problem(proposal.request))
    assert modeling.restore_request(stored) == proposal.request
    assert run_solve(modeling.restore_request(stored)).objective == pytest.approx(
        original.objective
    )


@pytest.mark.parametrize(
    ("name", "raw", "reason"),
    [
        ("decline_model", '{"reason":"需要二次项"}', "超出建模范围"),
        ("request_details", '{"reason":"每小时的成本是多少？"}', "需要补充信息"),
        ("exec", "{}", "未注册"),
        ("make_linear_model", '{"variables":[],"variables":[]}', "重复声明"),
        ("make_linear_model", "hello", "无效 JSON"),
        ("make_linear_model", '{"javascript":"anything"}', "缺少字段"),
        ("request_details", '{"reason":" "}', "简短文本"),
    ],
)
def test_only_registered_valid_actions_are_applied(
    monkeypatch: pytest.MonkeyPatch, name: str, raw: str, reason: str
) -> None:
    provider(monkeypatch, name, raw)
    with pytest.raises(ValueError, match=reason):
        modeling.propose_model("测试建模", should_stop=lambda: False)


def test_discard_truncated_raced_and_cancelled_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    client = provider(monkeypatch, "make_linear_model", json.dumps(action()), FinishReason.LENGTH)
    with pytest.raises(ValueError, match="中断"):
        modeling.propose_model("测试", should_stop=lambda: False)
    client.complete.return_value.finish_reason = FinishReason.STOP
    client.complete.return_value.tool_calls *= 2
    with pytest.raises(ValueError, match="一个完整"):
        modeling.propose_model("测试", should_stop=lambda: False)
    stopped = iter([False, True])
    with pytest.raises(ValueError, match="取消"):
        modeling.propose_model("测试", should_stop=lambda: next(stopped))
    client.complete.reset_mock()
    with pytest.raises(ValueError, match="取消"):
        modeling.propose_model("测试", should_stop=lambda: True)
    client.complete.assert_not_called()


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda a: a.update({"variables": []}), "变量数量"),
        (lambda a: a["variables"].append(a["variables"][0]), "变量名重复"),
        (lambda a: a["constraints"].append(a["constraints"][0]), "约束名重复"),
        (lambda a: a["variables"][0].update({"upper": 0}), "下界大于上界"),
        (lambda a: a["variables"][0].pop("lower"), "缺少字段"),
        (lambda a: a["variables"][1].update({"integer": True}), "未注册"),
        (lambda a: a["constraints"][0].update({"rhs": float("inf")}), "有限实数"),
        (lambda a: a["constraints"][0].update({"sense": "<"}), "关系"),
        (lambda a: a["objective"].update({"direction": "multi"}), "方向"),
        (lambda a: a["objective"].update({"coefficients": {"村道": 2}}), "未知变量"),
        (lambda a: a["objective"].update({"constant": False}), "有限实数"),
    ],
)
def test_model_validation_is_atomic(change: Callable[[JsonObject], None], error: str) -> None:
    data = action()
    change(data)
    with pytest.raises(ValueError, match=error):
        linear_model_action(data)


def test_sparse_and_named_history_keep_shape_order_and_units() -> None:
    model = linear_model_action(action())
    request = modeling.restore_request(model)
    problem = build_problem(request)
    sparse_model = replace(problem, matrix=sparse.csr_matrix(np.asarray(problem.matrix)))
    assert modeling.restore_request(sparse_model) == request
    assert modeling.restore_request(encode_model(sparse_model)) == request


def test_refuse_oversized_history_before_conversion(monkeypatch: pytest.MonkeyPatch) -> None:
    request = modeling.restore_request(linear_model_action(action()))
    stored = encode_model(build_problem(request))
    decoder = Mock(side_effect=AssertionError("应在解码之前拒绝"))
    monkeypatch.setattr(modeling, "decode_model", decoder)
    stored["matrix"] = {"storage": "coo", "shape": [2**31, 2**31], "data": []}
    with pytest.raises(ValueError, match="形状"):
        modeling.restore_request(stored)
    stored["variables"] = [{}] * 10_001
    stored["constraints"] = [{}] * 101
    with pytest.raises(ValueError, match="超出"):
        modeling.restore_request(stored)
    decoder.assert_not_called()
