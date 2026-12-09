"""UI 与数值内核之间唯一的求解通道。

分层依据 00-base.md §5：依赖方向 app → services → (core, solvers)，
❌ UI 禁止直接 import mathagent.solvers。本模块不含 Qt、不碰 QWidget，
可在无界面 / 工作进程内被冒烟测试直接调用。

接口依据《计算内核开放接口与联调手册》：mathagent.solvers.solve(problem, options)
是同步函数，结果按 solve_status 分支读取；空目标值不得当作 0 利润。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from mathagent.core.lp_types import Constraint, Problem, Solution, SolveOptions, Variable
from mathagent.solvers import solve

Direction = Literal["min", "max"]


@dataclass(frozen=True, slots=True)
class SolveRequest:
    """一次求解的输入快照（不可变，便于按 run_id 复算与导出）。"""

    variables: tuple[Variable, ...]
    objective: tuple[float, ...]
    matrix: tuple[tuple[float, ...], ...]
    constraints: tuple[Constraint, ...]
    rhs: tuple[float, ...]
    direction: Direction = "max"
    constant: float = 0.0
    objective_unit: str = "万元"
    time_limit_seconds: float = 30.0


def build_problem(request: SolveRequest) -> Problem:
    """把 UI 快照翻译成内核 Problem；变量 ID 与约束 ID 原样保留。"""
    return Problem(
        variables=request.variables,
        objective=request.objective,
        matrix=request.matrix,
        constraints=request.constraints,
        rhs=request.rhs,
        direction=request.direction,
        constant=request.constant,
        objective_unit=request.objective_unit,
    )


def run_solve(request: SolveRequest) -> Solution:
    """同步求解；调用方负责放进工作线程（见 app/services_bridge.py）。"""
    return solve(
        build_problem(request),
        SolveOptions(time_limit_seconds=request.time_limit_seconds),
    )


def production_request(machine_hours: float = 4.0) -> SolveRequest:
    """C2 排产基线：max 3·甲 + 2·乙，甲 ≤ 2、乙 ≤ 3、甲 + 乙 ≤ 机时。

    《分工说明书》签收口径：机时 4 得 10，改成 3 得 8。
    变量上下界由 Variable 承载，因此矩阵只需一行机时约束。
    """
    variables = (Variable("甲", "批", 0.0, 2.0), Variable("乙", "批", 0.0, 3.0))
    constraints = (Constraint("机时", "<=", "机时"),)
    return SolveRequest(
        variables=variables,
        objective=(3.0, 2.0),
        matrix=((1.0, 1.0),),
        constraints=constraints,
        rhs=(machine_hours,),
        direction="max",
        objective_unit="万元",
    )
