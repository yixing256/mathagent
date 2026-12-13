"""可从建模工具和脚本入口共同使用的连续线性模型动作。"""

from __future__ import annotations

import math
from typing import Literal

from mathagent.core.contracts import Constraint, JsonObject, JsonValue, Objective, Problem, Variable

MAX_VARIABLES = 64
MAX_CONSTRAINTS = 128
MAX_NAME_LENGTH = 80
MODEL_SCOPE = (
    f"一句话建模支持单目标连续线性规划，1–{MAX_VARIABLES} 个变量、"
    f"1–{MAX_CONSTRAINTS} 条线性约束，可设上下界、单位和目标常数。"
    "整数、非线性、多目标与预测任务超出此入口范围。"
)


def _fields(value: JsonValue, required: set[str], optional: set[str], label: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ValueError(f"{label}必须是对象")
    missing = required - value.keys()
    if missing:
        raise ValueError(f"{label}缺少字段 {', '.join(sorted(missing))}")
    extra = value.keys() - required - optional
    if extra:
        raise ValueError(f"{label}含有未注册字段 {', '.join(sorted(extra))}")
    return value


def _text(value: JsonValue, field: str, *, optional: bool = False) -> str:
    if (
        not isinstance(value, str)
        or not value.isprintable()
        and value != ""
        or len(value) > MAX_NAME_LENGTH
        or not optional
        and not value.strip()
    ):
        raise ValueError(f"{field}须为 {MAX_NAME_LENGTH} 字以内的可显示文本")
    return value.strip()


def _number(value: JsonValue, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, float | int):
        raise ValueError(f"{field}须为有限实数")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{field}超出有限实数范围") from error
    if not math.isfinite(number):
        raise ValueError(f"{field}须为有限实数")
    return number


def _variable(value: JsonValue) -> Variable:
    item = _fields(value, {"id", "lower", "upper"}, {"unit"}, "变量")
    name = _text(item["id"], "变量名")
    lower = None if item["lower"] is None else _number(item["lower"], f"{name}下界")
    upper = None if item["upper"] is None else _number(item["upper"], f"{name}上界")
    if lower is not None and upper is not None and lower > upper:
        raise ValueError(f"{name}的下界大于上界")
    return Variable(name, name, _text(item.get("unit", ""), "单位", optional=True), lower, upper)


def _coefficients(value: JsonValue, ids: set[str], label: str) -> dict[str, float]:
    if not isinstance(value, dict) or not value:
        raise ValueError(f"{label}须提供按变量名对应的系数")
    if unknown := value.keys() - ids:
        raise ValueError(f"{label}引用了未知变量 {', '.join(sorted(unknown))}")
    return {
        key: _number(coefficient, f"{label}的 {key} 系数") for key, coefficient in value.items()
    }


def _constraint(value: JsonValue, ids: set[str]) -> Constraint:
    item = _fields(value, {"id", "coefficients", "sense", "rhs"}, {"unit"}, "约束")
    name = _text(item["id"], "约束名")
    sense = item["sense"]
    if sense not in ("<=", ">=", "="):
        raise ValueError(f"{name}的关系须为 <=、>= 或 =")
    relation: Literal["<=", ">=", "=="] = (
        "==" if sense == "=" else (">=" if sense == ">=" else "<=")
    )
    return Constraint(
        name,
        _coefficients(item["coefficients"], ids, name),
        relation,
        _number(item["rhs"], f"{name}右端"),
        _text(item.get("unit", ""), "单位", optional=True),
    )


def linear_model_action(value: JsonValue) -> Problem:
    """Validate a complete action before constructing any model state."""
    action = _fields(value, {"variables", "objective", "constraints"}, set(), "建模动作")
    items, rows = action["variables"], action["constraints"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_VARIABLES:
        raise ValueError(f"变量数量须在 1 到 {MAX_VARIABLES} 之间")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CONSTRAINTS:
        raise ValueError(f"约束数量须在 1 到 {MAX_CONSTRAINTS} 之间")
    variables = tuple(_variable(item) for item in items)
    ids = {v.id for v in variables}
    if len(ids) != len(variables):
        raise ValueError("变量名重复，请给每个变量取不同的名字")
    obj = _fields(action["objective"], {"direction", "coefficients"}, {"constant", "unit"}, "目标")
    direction = obj["direction"]
    if direction not in ("max", "min"):
        raise ValueError("目标方向须为 max 或 min")
    objective = Objective(
        "max" if direction == "max" else "min",
        _coefficients(obj["coefficients"], ids, "目标"),
        _number(obj.get("constant", 0), "目标常数"),
        _text(obj.get("unit", ""), "目标单位", optional=True),
    )
    constraints = tuple(_constraint(row, ids) for row in rows)
    if len({row.name for row in constraints}) != len(constraints):
        raise ValueError("约束名重复，请给每条约束取不同的名字")
    return Problem("连续线性规划", variables, objective, constraints)
