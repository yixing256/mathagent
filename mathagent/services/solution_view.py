"""把 E 的 Problem/Solution 折成一条 run 记录。

D 不 import E 的代码（角色包里 ai/ 与 services/ 都不许依赖 solvers/），
所以这里只按属性名读：`problem.variables[].id/unit`、`problem.direction`、
`solution.solve_status/values/objective/objective_unit`。传入 dict 也行。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mathagent.core.contracts import RunRecord

_GOAL_BY_DIRECTION = {
    "max": "让目标尽量大",
    "min": "让目标尽量小",
}


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    """E 的对象与 B 传的 dict 都能读。"""
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _status_text(raw: Any) -> str:
    """SolveStatus 是枚举，取它的 value；已经是字符串就原样用。

    缺状态时返回空串，交给 summary_line 报「数据不完整」；不要变成 "None"，
    否则摘要会对用户说「求解状态是 None（这个状态 D 还不认识）」。
    """
    if raw is None:
        return ""
    text = str(getattr(raw, "value", raw))
    return "" if text in ("", "None") else text


def _constraint_view(model: Any, solution: Any) -> list[dict[str, Any]]:
    senses = {_attr(c, "id"): _attr(c, "sense", "") for c in _attr(model, "constraints", ())}
    rows = []
    for item in _attr(solution, "diagnostics", ()):
        if _attr(item, "kind") != "constraint":
            continue
        name = _attr(item, "entity_id")
        unit = _attr(item, "unit", "")
        rows.append(
            {
                "text": f"{name} {senses.get(name, '')} {_attr(item, 'limit')}{unit}",
                "slack": _attr(item, "slack"),
                "residual": _attr(item, "residual"),
                "unit": unit,
            }
        )
    return rows


def _result_details(solution: Any) -> list[str]:
    details = []
    for key, label in (
        ("stationarity_error", "一阶驻点误差"),
        ("dual_bound", "目标界"),
        ("absolute_gap", "绝对差距"),
        ("mip_gap", "相对差距"),
        ("rss", "残差平方和"),
        ("weighted_rss", "加权残差平方和"),
        ("rank", "秩"),
        ("dof", "自由度"),
    ):
        number = _attr(solution, key)
        if number is not None:
            unit = (
                _attr(solution, "objective_unit", "")
                if key in {"dual_bound", "absolute_gap"}
                else ""
            )
            details.append(f"{label} {number}{unit}")
    warnings = {
        "rank_deficient": "秩亏，拟合参数可能不唯一",
        "ill_conditioned": "拟合病态，参数对输入扰动敏感",
    }
    details.extend(warnings.get(w, w) for w in _attr(solution, "warnings", ()))
    predictions, residuals = _attr(solution, "predictions"), _attr(solution, "residuals")
    if predictions is not None and residuals is not None:
        count = min(len(predictions), len(residuals))
        for i in range(min(count, 3)):
            details.append(f"第 {i + 1} 个样本预测 {predictions[i]}，残差 {residuals[i]}")
        if count > 3:
            details.append(f"以上为 {count} 个样本中的前 3 个")
    for issue in _attr(solution, "issues", ())[:3]:
        message = _attr(issue, "message")
        if message:
            details.append(str(message))
    return details


def run_from_solution(
    problem: Any,
    solution: Any,
    run_id: str,
    *,
    goal: str | None = None,
    constraints: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成 ExplainService 能直接吃的一条记录。

    `goal` 不给时按 `problem.direction` 编一句中性的目标描述——E 的 Problem
    里没有目标那句話，只有方向与系数。
    """
    from mathagent.core.dynamic_types import TimeResponse

    if isinstance(solution, TimeResponse):
        return {
            "run_id": run_id,
            "status": "simulated",
            "objective_text": "模拟动态系统的时域响应",
            "values": {"目标": solution.target, "输出终值": solution.output[-1]},
            "details": [f"采样点数 {len(solution.time)}"],
        }
    model = _attr(problem, "linear", problem)
    fit = _attr(model, "parameters") is not None or _attr(solution, "parameters") is not None
    variables = _attr(model, "parameters" if fit else "variables", ())
    # E 的对象按属性名读，存坏的 JSON 里可能是个数字/字符串；迭代它会 TypeError。
    if not isinstance(variables, list | tuple):
        variables = ()
    units = {
        str(_attr(variable, "id", "")): str(_attr(variable, "unit", "") or "")
        for variable in variables
    }
    direction = str(_attr(model, "direction", "") or "")
    status = _status_text(_attr(solution, "solve_status"))
    incumbent = _attr(solution, "incumbent") if status == "limit_reached" else None
    result = solution if incumbent is None else incumbent
    raw_values = _attr(result, "parameters" if fit else "values", {})
    values: dict[Any, Any] = dict(raw_values) if isinstance(raw_values, Mapping) else {}
    default_goal = "拟合样本数据" if fit else _GOAL_BY_DIRECTION.get(direction, "把这道题算清楚")
    return {
        "run_id": run_id,
        "objective_text": goal or default_goal,
        "status": status,
        "has_incumbent": incumbent is not None,
        "values": values,
        "units": {name: unit for name, unit in units.items() if unit},
        "objective_value": _attr(result, "objective", None),
        "objective_unit": str(_attr(solution, "objective_unit", "") or ""),
        "constraints": _constraint_view(model, solution)
        if constraints is None
        else list(constraints),
        "details": _result_details(solution),
    }


def run_from_record(record: RunRecord) -> dict[str, Any]:
    """从 A 的指定运行生成可预览的摘要视图，解码时使用该运行保存的模型和结果。"""
    from .model_codec import decode_model, decode_solution

    model = decode_model(record.problem)
    if record.solution is None:
        return run_from_solution(model, {"solve_status": record.status}, record.run_id)
    return run_from_solution(model, decode_solution(record.solution), record.run_id)
