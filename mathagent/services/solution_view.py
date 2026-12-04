"""把 E 的 Problem/Solution 折成一条 run 记录。

D 不 import E 的代码（角色包里 ai/ 与 services/ 都不许依赖 solvers/），
所以这里只按属性名读：`problem.variables[].id/unit`、`problem.direction`、
`solution.solve_status/values/objective/objective_unit`。传入 dict 也行。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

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
    variables = _attr(problem, "variables", ()) or ()
    # E 的对象按属性名读，存坏的 JSON 里可能是个数字/字符串；迭代它会 TypeError。
    if not isinstance(variables, list | tuple):
        variables = ()
    units = {
        str(_attr(variable, "id", "")): str(_attr(variable, "unit", "") or "")
        for variable in variables
    }
    direction = str(_attr(problem, "direction", "") or "")
    raw_values = _attr(solution, "values", {})
    values: dict[Any, Any] = dict(raw_values) if isinstance(raw_values, Mapping) else {}
    return {
        "run_id": run_id,
        "objective_text": goal or _GOAL_BY_DIRECTION.get(direction, "把这道题算清楚"),
        "status": _status_text(_attr(solution, "solve_status", "")),
        "values": values,
        "units": {name: unit for name, unit in units.items() if unit},
        "objective_value": _attr(solution, "objective", None),
        "objective_unit": str(_attr(solution, "objective_unit", "") or ""),
        "constraints": list(constraints or ()),
    }
