"""手算回归（C 区块）：模型必须复现手算答案 10 / 8 / 17，无解题不得有可行点。

E 的求解器尚未接入，这里用测试内置的二维顶点枚举独立验证：
线性规划的最优解必在可行域顶点取到。枚举所有边界线交点，
筛选可行点，比较目标值——与手算基线互为对照。
基线变化必须解释原因，禁止把“更新基线”当修复（11-role-core §5）。
"""

from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import pytest

from mathagent.core.contracts import Problem
from mathagent.core.tolerance import ATOL, RTOL
from mathagent.services.csv_import import read_table
from mathagent.services.model_templates.production import build_problem, default_spec

REG = Path(__file__).parent
CASES = ("hours4", "hours3", "swapped_hours3", "fixed7", "infeasible")


def close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=RTOL, abs_tol=ATOL)


def objective_at(problem: Problem, point: dict[str, float]) -> float:
    value = problem.objective.constant
    for var_id, coef in problem.objective.coefficients.items():
        value += coef * point[var_id]
    return value


def feasible(problem: Problem, point: dict[str, float]) -> bool:
    for v in problem.variables:
        x = point[v.id]
        if v.lower is not None and x < v.lower - ATOL:
            return False
        if v.upper is not None and x > v.upper + ATOL:
            return False
    for c in problem.constraints:
        lhs = sum(coef * point[var_id] for var_id, coef in c.coefficients.items())
        slack = lhs - c.rhs
        tol = ATOL + RTOL * abs(c.rhs)
        if c.sense == "<=" and slack > tol:
            return False
        if c.sense == ">=" and slack < -tol:
            return False
        if c.sense == "==" and abs(slack) > tol:
            return False
    return True


def vertex_optimum(problem: Problem) -> float | None:
    """二维顶点枚举。只用于回归测试，不是求解器实现。"""
    ids = [v.id for v in problem.variables]
    assert len(ids) == 2, "回归小题均为两变量"
    lines: list[tuple[float, float, float]] = []
    for c in problem.constraints:
        lines.append((c.coefficients.get(ids[0], 0.0), c.coefficients.get(ids[1], 0.0), c.rhs))
    for v in problem.variables:
        for bound in (v.lower, v.upper):
            if bound is not None:
                a = (1.0, 0.0) if v.id == ids[0] else (0.0, 1.0)
                lines.append((a[0], a[1], bound))
    best: float | None = None
    for (a1, b1, r1), (a2, b2, r2) in itertools.combinations(lines, 2):
        det = a1 * b2 - a2 * b1
        if abs(det) < ATOL:
            continue
        x = (r1 * b2 - r2 * b1) / det
        y = (a1 * r2 - a2 * r1) / det
        point = {ids[0]: x, ids[1]: y}
        if not feasible(problem, point):
            continue
        value = objective_at(problem, point)
        if best is None or value > best:
            best = value
    return best


@pytest.mark.parametrize("case", CASES)
def test_hand_computed_regression(case: str) -> None:
    expected = json.loads((REG / "expected" / f"{case}.json").read_text(encoding="utf-8"))
    spec = default_spec()
    table = read_table(REG / "cases" / f"{case}.csv", spec)
    assert not table.issues
    problem = build_problem(
        table, spec, total_hours=expected["total_hours"], fixed_income=expected["fixed_income"]
    )

    optimum = vertex_optimum(problem)
    if expected["status"] == "infeasible":
        assert optimum is None, "无解题不应存在任何可行顶点"
        return

    assert optimum is not None
    assert close(optimum, expected["objective_value"]), (
        f"{case}: 模型最优值 {optimum} 与手算 {expected['objective_value']} 不符"
    )
    solution: dict[str, float] = expected["solution"]
    assert feasible(problem, solution), f"{case}: 手算方案不满足模型限制"
    assert close(objective_at(problem, solution), expected["objective_value"])
    assert close(objective_at(problem, solution), optimum)
