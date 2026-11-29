"""Mixed-integer linear optimization with certified incumbent handling."""

from __future__ import annotations
from dataclasses import replace
from time import perf_counter
import numpy as np
import scipy  # type: ignore[import-untyped]  # approved SciPy wheels do not include typing metadata
from scipy.optimize import Bounds, LinearConstraint, milp  # type: ignore[import-untyped]
from mathagent.core.lp_types import Issue, Metrics, SolveOptions, SolveStatus as Status
from mathagent.core.mip_types import (
    MixedIntegerProblem,
    MixedIntegerSolution,
    Incumbent,
)
from .lp_compile import compile_problem, CompileError
from ._highs_scale import prepare_highs
from .lp_backend import _time_limit
from .lp_verify import verify


def solve_mip(
    problem: MixedIntegerProblem, options: SolveOptions | None = None
) -> MixedIntegerSolution:
    start = perf_counter()
    p = problem.linear
    metrics = Metrics(method="highs-milp", backend_version=scipy.__version__)
    seconds = _time_limit(options or SolveOptions())
    if seconds is None:
        return MixedIntegerSolution(
            Status.INVALID_INPUT,
            metrics,
            issues=(Issue("invalid_limit", "time_limit_seconds", "时限须为正"),),
        )
    try:
        original = compile_problem(p)
        ids = original.variable_ids
        domains = problem.integer_ids + problem.binary_ids
        if len(set(domains)) != len(domains) or not set(domains) <= set(ids):
            raise CompileError(
                Issue("invalid_domains", "integer_ids", "变量 ID 重复或不存在")
            )
        binary = set(problem.binary_ids)
        discrete = set(domains)
        mask = np.array([name in discrete for name in ids])
        binaries = np.array([name in binary for name in ids])
        bounds = original.bounds.copy()
        bounds[binaries, 0] = np.maximum(bounds[binaries, 0], 0)
        bounds[binaries, 1] = np.minimum(bounds[binaries, 1], 1)
        bounds[mask, 0] = np.ceil(bounds[mask, 0])
        bounds[mask, 1] = np.floor(bounds[mask, 1])
        invalid = np.flatnonzero(bounds[:, 0] > bounds[:, 1])
        if invalid.size:
            i = int(invalid[0])
            raise CompileError(
                Issue(
                    "empty_domain", "bounds", "整数域为空", column=i, entity_id=ids[i]
                ),
                Status.INFEASIBLE,
            )
        model, factor = prepare_highs(replace(original, bounds=bounds))
    except CompileError as exc:
        return MixedIntegerSolution(
            exc.status,
            replace(metrics, compile_seconds=perf_counter() - start),
            issues=(exc.issue,),
        )
    constraints = []
    if model.A_ub is not None:
        constraints.append(LinearConstraint(model.A_ub, -np.inf, model.b_ub))
    if model.A_eq is not None:
        constraints.append(LinearConstraint(model.A_eq, model.b_eq, model.b_eq))
    begin = perf_counter()
    try:
        raw = milp(
            model.c,
            integrality=mask.astype(int),
            bounds=Bounds(*bounds.T),
            constraints=constraints,
            options={"time_limit": seconds, "mip_rel_gap": 0.0},
        )
    except (ValueError, RuntimeError, ArithmeticError) as exc:
        return MixedIntegerSolution(
            Status.NUMERICAL_FAILURE,
            metrics,
            issues=(Issue("backend", "milp", str(exc)),),
        )
    checked_at = perf_counter()
    metrics = replace(
        metrics,
        compile_seconds=begin - start,
        solve_seconds=checked_at - begin,
        raw_status=raw.status,
        raw_message=raw.message,
    )
    status = {
        0: Status.OPTIMAL,
        1: Status.LIMIT_REACHED,
        2: Status.INFEASIBLE,
        3: Status.UNBOUNDED,
    }.get(raw.status, Status.NUMERICAL_FAILURE)
    if (
        bool(raw.success) != (raw.status == 0)
        or "(highs status 2:" in str(raw.message).lower()
    ):
        status = Status.NUMERICAL_FAILURE
    bound = raw.get("mip_dual_bound")
    if bound is not None:
        bound = float(bound) * factor * original.sign + original.constant
        if not np.isfinite(bound):
            bound = None
    gap = raw.get("mip_gap")
    if gap is not None and not np.isfinite(gap):
        gap = None
    result = MixedIntegerSolution(
        status,
        metrics,
        dual_bound=bound,
        node_count=raw.get("mip_node_count"),
        mip_gap=gap,
        objective_unit=p.objective_unit,
    )
    if status not in (Status.OPTIMAL, Status.LIMIT_REACHED) or (
        status == Status.LIMIT_REACHED and raw.x is None
    ):
        return result
    x = np.asarray(raw.x)
    if x.shape != (len(ids),) or x.dtype.kind not in "fiu" or not np.isfinite(x).all():
        issue = Issue("invalid_candidate", "backend.x", "候选形状或数值无效")
    else:
        x = x.astype(float, copy=True)
        rounded = np.rint(x[mask])
        bad = np.flatnonzero(np.abs(rounded - x[mask]) > 1e-6)
        if bad.size:
            i = int(np.flatnonzero(mask)[bad[0]])
            issue = Issue(
                "integrality",
                "backend.x",
                "候选违反整数条件",
                column=i,
                entity_id=ids[i],
            )
        elif np.any((x[binaries] < -1e-6) | (x[binaries] > 1 + 1e-6)):
            issue = Issue("binary", "backend.x", "候选违反二元边界")
        else:
            x[mask] = rounded
            verified = verify(p, original, x, raw.fun, factor)
            if verified.objective is not None and not verified.issues:
                result = replace(
                    result,
                    metrics=replace(
                        metrics, verify_seconds=perf_counter() - checked_at
                    ),
                    absolute_gap=None
                    if bound is None
                    else abs(verified.objective - bound),
                    diagnostics=verified.diagnostics,
                    max_violation=verified.max_violation,
                )
                if status == Status.LIMIT_REACHED:
                    return replace(
                        result, incumbent=Incumbent(verified.values, verified.objective)
                    )
                return replace(
                    result, objective=verified.objective, values=verified.values
                )
            issue = verified.issues[0]
    return replace(
        result,
        solve_status=Status.NUMERICAL_FAILURE if status == Status.OPTIMAL else status,
        issues=(issue,),
    )
