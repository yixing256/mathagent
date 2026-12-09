from dataclasses import dataclass, field
from typing import Literal

from numpy.typing import ArrayLike

from .lp_types import Diagnostic, Issue, Metrics, SolveOptions, Variable


@dataclass(frozen=True, slots=True)
class FormulaConstraint:
    id: str
    formula: str
    sense: Literal["<=", ">=", "="]
    rhs: float
    unit: str = ""


@dataclass(frozen=True, slots=True)
class NonlinearProblem:
    variables: tuple[Variable, ...]
    initial: ArrayLike
    objective: str
    constraints: tuple[FormulaConstraint, ...] = ()
    direction: Literal["min", "max"] = "min"
    objective_unit: str = ""


@dataclass(frozen=True, slots=True)
class NonlinearOptions(SolveOptions):
    max_iterations: int = 500
    ftol: float = 1e-12


@dataclass(frozen=True, slots=True)
class NonlinearSolution:
    solve_status: str
    metrics: Metrics
    values: dict[str, float] = field(default_factory=dict)
    objective: float | None = None
    objective_unit: str = ""
    diagnostics: tuple[Diagnostic, ...] = ()
    stationarity_error: float | None = None
    issues: tuple[Issue, ...] = ()
