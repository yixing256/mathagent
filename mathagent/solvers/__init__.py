"""Synchronous numerical entry point used by the worker process."""

from __future__ import annotations

from typing import TYPE_CHECKING, overload

from mathagent.core.contracts import Problem as NamedProblem

if TYPE_CHECKING:
    from mathagent.core.dynamic_types import DynamicModel, TimeResponse
    from mathagent.core.fit_types import CurveFitProblem, FitSolution
    from mathagent.core.lp_types import Problem, Solution, SolveOptions
    from mathagent.core.mip_types import MixedIntegerProblem, MixedIntegerSolution
    from mathagent.core.nonlinear_types import NonlinearProblem, NonlinearSolution


@overload
def solve(problem: Problem | NamedProblem, options: SolveOptions | None = None) -> Solution: ...


@overload
def solve(
    problem: MixedIntegerProblem, options: SolveOptions | None = None
) -> MixedIntegerSolution: ...


@overload
def solve(problem: NonlinearProblem, options: SolveOptions | None = None) -> NonlinearSolution: ...


@overload
def solve(problem: CurveFitProblem, options: SolveOptions | None = None) -> FitSolution: ...


@overload
def solve(problem: DynamicModel, options: SolveOptions | None = None) -> TimeResponse: ...


def solve(
    problem: Problem
    | NamedProblem
    | MixedIntegerProblem
    | NonlinearProblem
    | CurveFitProblem
    | DynamicModel,
    options: SolveOptions | None = None,
) -> Solution | MixedIntegerSolution | NonlinearSolution | FitSolution | TimeResponse:
    from mathagent.core.dynamic_types import DynamicModel
    from mathagent.core.mip_types import MixedIntegerProblem

    if isinstance(problem, DynamicModel):
        from .time_domain import simulate

        if options is not None:
            raise ValueError("动态仿真的采样周期和步数由动态模型定义")
        return simulate(problem)

    if isinstance(problem, MixedIntegerProblem):
        from .mip import solve_mip

        return solve_mip(problem, options)
    from mathagent.core.nonlinear_types import NonlinearProblem

    if isinstance(problem, NonlinearProblem):
        from .nonlinear import solve_nonlinear

        return solve_nonlinear(problem, options)
    from mathagent.core.fit_types import CurveFitProblem

    if isinstance(problem, CurveFitProblem):
        from .curve_fit import solve_fit

        return solve_fit(problem, options)
    from .lp_backend import solve_lp

    return solve_lp(
        problem.to_linear_problem() if isinstance(problem, NamedProblem) else problem, options
    )
