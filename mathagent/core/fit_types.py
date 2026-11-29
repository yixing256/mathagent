from dataclasses import dataclass, field
from numpy.typing import ArrayLike
from typing import Literal
from .lp_types import Variable, FloatArray, Metrics, Issue


@dataclass(frozen=True, slots=True)
class CurveFitProblem:
    x: ArrayLike
    y: ArrayLike
    model: Literal["polynomial", "exponential", "custom"] = "polynomial"
    degree: int = 1
    formula: str = ""
    parameters: tuple[Variable, ...] = ()
    initial: ArrayLike | None = None
    weights: ArrayLike | None = None


@dataclass(frozen=True, slots=True)
class FitSolution:
    solve_status: str
    metrics: Metrics
    parameters: dict[str, float] = field(default_factory=dict)
    predictions: FloatArray | None = None
    residuals: FloatArray | None = None
    rss: float | None = None
    weighted_rss: float | None = None
    rank: int | None = None
    dof: int | None = None
    sample_indices: tuple[int, ...] = ()
    warnings: tuple[str, ...] = ()
    issues: tuple[Issue, ...] = ()
