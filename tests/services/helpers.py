"""Shared fixtures for project, task, codec, and export tests."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from mathagent.core.lp_types import (
    Constraint,
    Metrics,
    Problem,
    Solution,
    SolveStatus,
    Variable,
)


@dataclass(frozen=True, slots=True)
class ProfitCase:
    problem: Problem
    solution: Solution


def profit_case(objective_value: float = 10.0) -> ProfitCase:
    problem = Problem(
        variables=(
            Variable("甲", "批", lower=0),
            Variable("乙", "批", lower=0),
        ),
        objective=np.array([3.0, 2.0]),
        matrix=np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]),
        constraints=(
            Constraint("甲上限", "<=", "批"),
            Constraint("乙上限", "<=", "批"),
            Constraint("机时", "<=", "小时"),
        ),
        rhs=np.array([2.0, 2.0, 4.0]),
        direction="max",
        objective_unit="万元",
    )
    solution = Solution(
        solve_status=SolveStatus.OPTIMAL,
        metrics=Metrics(
            compile_seconds=0.001,
            solve_seconds=0.002,
            verify_seconds=0.003,
            iterations=2,
            backend_version="test",
            method="highs-ds",
            raw_status=0,
            raw_message="optimal",
        ),
        values={"甲": 2.0, "乙": 2.0},
        objective=objective_value,
        objective_unit="万元",
    )
    return ProfitCase(problem, solution)
