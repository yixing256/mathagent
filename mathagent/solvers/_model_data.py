"""Validation shared by the formula-based numerical models."""

from time import perf_counter
import numpy as np
from numpy.typing import ArrayLike
from mathagent.core.lp_types import Issue, SolveOptions, FloatArray, Variable
from .formula import FormulaError


class ModelError(ValueError):
    def __init__(
        self,
        field: str,
        message: str,
        *,
        row: int | None = None,
        column: int | None = None,
        entity_id: str | None = None,
    ):
        super().__init__(message)
        self.issue = Issue("invalid_input", field, message, row, column, entity_id)


def deadline(options: SolveOptions | None) -> float:
    seconds = 30.0 if options is None else options.time_limit_seconds
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or not np.isfinite(seconds)
        or seconds <= 0
    ):
        raise ModelError("time_limit_seconds", "时限须为正的有限秒数")
    return perf_counter() + seconds


def tick(end: float) -> None:
    if perf_counter() >= end:
        raise TimeoutError("已达时限")


def vector(value: ArrayLike, field: str) -> FloatArray:
    try:
        source = np.asarray(value)
        if source.ndim != 1 or source.dtype.kind not in "iuf":
            raise ValueError()
        a = np.asarray(source, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ModelError(field, "需要一维实数向量") from exc
    bad = np.flatnonzero(~np.isfinite(a))
    if bad.size:
        raise ModelError(field, "需要有限值", row=int(bad[0]))
    return a


def bounds(variables: tuple[Variable, ...]) -> tuple[FloatArray, FloatArray]:
    names = tuple(v.id for v in variables)
    if not names or len(set(names)) != len(names):
        raise ModelError("variables", "变量须非空且 ID 唯一")
    lo = np.array(
        [v.lower if v.lower is not None else -np.inf for v in variables], dtype=float
    )
    hi = np.array(
        [v.upper if v.upper is not None else np.inf for v in variables], dtype=float
    )
    bad = np.flatnonzero(
        np.isnan(lo) | np.isnan(hi) | (lo > hi) | np.isposinf(lo) | np.isneginf(hi)
    )
    if bad.size:
        i = int(bad[0])
        raise ModelError("bounds", "无效边界", column=i, entity_id=names[i])
    return lo, hi


def formula_issue(exc: FormulaError, field: str) -> Issue:
    return Issue("formula_error", field, str(exc), column=exc.position)
