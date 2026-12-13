"""Build a solver request from one registered action and retain its provenance."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from scipy.sparse import sparray, spmatrix  # type: ignore[import-untyped]  # SciPy lacks stubs.

from mathagent.ai.contracts import FinishReason, LLMRequest, Message, ToolSpec
from mathagent.ai.errors import LLMError
from mathagent.core.contracts import JsonObject, JsonValue, new_id
from mathagent.core.contracts import Problem as NamedProblem
from mathagent.core.lp_types import Problem
from mathagent.core.model_actions import (
    MAX_CONSTRAINTS,
    MAX_NAME_LENGTH,
    MAX_VARIABLES,
    MODEL_SCOPE,
    linear_model_action,
)
from mathagent.services.api import KeyringStore, build_client
from mathagent.services.model_codec import decode_model
from mathagent.services.solve_service import SolveRequest

__all__ = ["MODEL_SCOPE", "ModelProposal", "propose_model", "restore_request"]


def _object(properties: dict[str, object], *required: str) -> dict[str, object]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


_NAME = {"type": "string", "minLength": 1, "maxLength": MAX_NAME_LENGTH}
_UNIT = {"type": "string", "maxLength": MAX_NAME_LENGTH}
_NUMBER = {"type": "number"}
_BOUND = {"type": ["number", "null"]}
_COEFFICIENTS = {
    "type": "object",
    "description": "键为变量 id，值为线性系数；已声明但省略的变量系数为零。",
    "additionalProperties": _NUMBER,
    "minProperties": 1,
    "maxProperties": MAX_VARIABLES,
}
_VARIABLE = _object(
    {"id": _NAME, "unit": _UNIT, "lower": _BOUND, "upper": _BOUND}, "id", "lower", "upper"
)
_CONSTRAINT = _object(
    {
        "id": _NAME,
        "coefficients": _COEFFICIENTS,
        "sense": {"enum": ["<=", ">=", "="]},
        "rhs": _NUMBER,
        "unit": _UNIT,
    },
    "id",
    "coefficients",
    "sense",
    "rhs",
)
_OBJECTIVE = _object(
    {
        "direction": {"enum": ["max", "min"]},
        "coefficients": _COEFFICIENTS,
        "constant": _NUMBER,
        "unit": _UNIT,
    },
    "direction",
    "coefficients",
)
_LINEAR = _object(
    {
        "variables": {
            "type": "array",
            "items": _VARIABLE,
            "minItems": 1,
            "maxItems": MAX_VARIABLES,
        },
        "objective": _OBJECTIVE,
        "constraints": {
            "type": "array",
            "items": _CONSTRAINT,
            "minItems": 1,
            "maxItems": MAX_CONSTRAINTS,
        },
    },
    "variables",
    "objective",
    "constraints",
)
_REASON = _object({"reason": {"type": "string", "minLength": 1, "maxLength": 500}}, "reason")
_TOOLS = (
    ToolSpec("make_linear_model", "根据用户原句声明连续线性规划。", _LINEAR),
    ToolSpec("request_details", "缺少影响模型的数据时，指出具体缺项。", _REASON),
    ToolSpec("decline_model", "用户要求超出建模能力时，说明具体原因。", _REASON),
)
_SYSTEM = (
    MODEL_SCOPE + " 仅调用一个已注册工具。按原句给出变量、量纲、边界、优化方向与约束，"
    "名称尽量沿用原句。无上下界用 null；不要编造参数、增加条件、放宽整数条件或自行选择目标。"
    "信息不足调用 request_details，超出范围调用 decline_model。"
    "不得输出界面、样式、脚本、自然语言解答或求解结果。"
)


@dataclass(frozen=True, slots=True)
class ModelProposal:
    request: SolveRequest
    snapshot: JsonObject


_EDITOR_MAX_CELLS = 1_000_000


def _check_size(n: int, m: int) -> None:
    if n < 1 or m < 1 or n * m > _EDITOR_MAX_CELLS:
        raise ValueError("模型为空或超出表单可编辑的 100 万个系数单元格。")


def _decode_bounded(payload: object) -> Problem:
    if not isinstance(payload, dict) or payload.get("kind") != "linear_problem":
        raise ValueError(f"此入口只可编辑连续线性规划。{MODEL_SCOPE}")
    variables, rows = payload.get("variables"), payload.get("constraints")
    if not isinstance(variables, list) or not isinstance(rows, list):
        raise ValueError("历史模型的变量或约束清单无效")
    n, m = len(variables), len(rows)
    _check_size(n, m)
    matrix = payload.get("matrix")
    if not isinstance(matrix, dict) or matrix.get("shape") != [m, n]:
        raise ValueError("历史模型的矩阵形状与变量、约束数量不符")
    data = matrix.get("data")
    if not isinstance(data, list):
        raise ValueError("历史模型缺少矩阵数据")
    if matrix.get("storage") == "dense":
        if len(data) != m or any(not isinstance(row, list) or len(row) != n for row in data):
            raise ValueError("历史模型的系数矩阵尺寸无效")
    elif matrix.get("storage") == "coo":
        if len(data) > _EDITOR_MAX_CELLS:
            raise ValueError("稀疏矩阵的系数过多，超出编辑范围")
        for field in ("row", "column"):
            index = matrix.get(field)
            if not isinstance(index, list) or len(index) != len(data):
                raise ValueError("历史模型的稀疏矩阵索引数与系数数目不符")
    for field, count in (("objective", n), ("rhs", m)):
        vector = payload.get(field)
        if not isinstance(vector, dict) or not isinstance(vector.get("data"), list):
            raise ValueError(f"历史模型的 {field} 无效")
        if vector.get("shape") != [count] or len(vector["data"]) != count:
            raise ValueError(f"历史模型的 {field} 尺寸无效")
    decoded = decode_model(payload)
    assert isinstance(decoded, Problem)
    return decoded


def restore_request(problem_payload: object) -> SolveRequest:
    """Recover an editable LP in a worker, checking dimensions before densifying."""
    if isinstance(problem_payload, NamedProblem):
        _check_size(len(problem_payload.variables), len(problem_payload.constraints))
        problem = problem_payload.to_linear_problem()
    elif isinstance(problem_payload, Problem):
        problem = problem_payload
    else:
        problem = _decode_bounded(problem_payload)
    n, m = len(problem.variables), len(problem.constraints)
    _check_size(n, m)
    matrix = problem.matrix
    if isinstance(matrix, spmatrix | sparray):
        if matrix.shape != (m, n):
            raise ValueError("稀疏矩阵尺寸与模型不符")
        matrix = matrix.toarray()
    coefficients = np.asarray(matrix, dtype=float)
    objective, rhs = (
        np.asarray(problem.objective, dtype=float),
        np.asarray(problem.rhs, dtype=float),
    )
    if coefficients.shape != (m, n) or objective.shape != (n,) or rhs.shape != (m,):
        raise ValueError("模型中的系数、变量和约束数量不一致")
    if not all(np.isfinite(array).all() for array in (coefficients, objective, rhs)):
        raise ValueError("模型中的系数须为有限实数")
    return SolveRequest(
        problem.variables,
        tuple(objective.tolist()),
        tuple(tuple(row) for row in coefficients.tolist()),
        problem.constraints,
        tuple(rhs.tolist()),
        problem.direction,
        problem.constant,
        problem.objective_unit,
    )


def _unique_fields(pairs: list[tuple[str, JsonValue]]) -> JsonObject:
    fields: JsonObject = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError(f"建模动作重复声明了字段 {name}")
        fields[name] = value
    return fields


def _read_action(raw: object) -> JsonValue:
    if not isinstance(raw, str) or len(raw) > 131072:
        raise ValueError("建模动作参数缺失或超长，请拆分问题后重试")
    try:
        value: JsonValue = json.loads(raw, object_pairs_hook=_unique_fields)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("建模服务返回了无效 JSON，请重试") from exc
    return value


def propose_model(
    sentence: str,
    *,
    should_stop: Callable[[], bool],
    protocol: str = "openai",
    model: str | None = None,
) -> ModelProposal:
    """Interpret one sentence via the configured provider; never execute provider text."""
    sentence = sentence.strip()
    if not sentence or len(sentence) > 8000:
        raise ValueError("请输入 1 到 8000 字的建模问题")
    if should_stop():
        raise ValueError("已取消建模")
    try:
        client = build_client(protocol, model, store=KeyringStore())
        request = LLMRequest(
            messages=(Message("user", sentence),),
            system=_SYSTEM,
            tools=_TOOLS,
            model=client.profile.default_model,
        )
        response = client.complete(request, should_stop=should_stop)
    except LLMError as error:
        raise ValueError(error.user_message) from error
    if should_stop():
        raise ValueError("已取消建模")
    if response.finish_reason in (
        FinishReason.LENGTH,
        FinishReason.ERROR,
        FinishReason.CONTENT_FILTER,
    ):
        raise ValueError("模型服务中断或拒绝了本次建模。请缩短描述或检查模型设置后重试")
    if len(response.tool_calls) != 1:
        raise ValueError("模型服务须返回一个完整建模动作，请重新提交")
    call = response.tool_calls[0]
    name = call.get("name")
    if name not in ("make_linear_model", "request_details", "decline_model"):
        raise ValueError("模型返回了未注册的建模动作")
    action = _read_action(call.get("arguments"))
    if name != "make_linear_model":
        if not isinstance(action, dict) or set(action) != {"reason"}:
            raise ValueError("服务须说明具体缺项或超出范围的原因")
        reason = action["reason"]
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ValueError("服务须用简短文本说明具体原因")
        if name == "request_details":
            raise ValueError(f"需要补充信息：{reason.strip()}")
        raise ValueError(f"超出建模范围：{reason.strip()}")
    request_model = restore_request(linear_model_action(action))
    return ModelProposal(
        request_model,
        {
            "revision_id": new_id("rev"),
            "parent_revision_id": None,
            "source": "natural_language",
            "sentence": sentence,
            "provider": response.provider,
            "model": response.model,
            "action": action,
        },
    )
