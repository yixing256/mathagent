from dataclasses import dataclass

from .lp_types import Problem, Solution


@dataclass(frozen=True, slots=True)
class MixedIntegerProblem:
    linear: Problem
    integer_ids: tuple[str, ...] = ()
    binary_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Incumbent:
    values: dict[str, float]
    objective: float


@dataclass(frozen=True, slots=True)
class MixedIntegerSolution(Solution):
    incumbent: Incumbent | None = None
    dual_bound: float | None = None
    absolute_gap: float | None = None
    mip_gap: float | None = None
    node_count: int | None = None
