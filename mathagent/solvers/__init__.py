"""Synchronous numerical entry point used by the worker process."""

from __future__ import annotations
from typing import TYPE_CHECKING, overload

if TYPE_CHECKING:
    from mathagent.core.lp_types import Problem, Solution, SolveOptions
    from mathagent.core.mip_types import MixedIntegerProblem, MixedIntegerSolution


@overload
def solve(problem: Problem, options: SolveOptions | None = None) -> Solution: ...


@overload
def solve(
    problem: MixedIntegerProblem, options: SolveOptions | None = None
) -> MixedIntegerSolution: ...


def solve(
    problem: Problem | MixedIntegerProblem, options: SolveOptions | None = None
) -> Solution | MixedIntegerSolution:
    from mathagent.core.mip_types import MixedIntegerProblem

    if isinstance(problem, MixedIntegerProblem):
        from .mip import solve_mip

        return solve_mip(problem, options)
    from .lp_backend import solve_lp

    return solve_lp(problem, options)
