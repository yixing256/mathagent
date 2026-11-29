"""Smooth constrained local optimization, verified in the original coordinates."""

from __future__ import annotations
from dataclasses import replace
from time import perf_counter
import numpy as np
import scipy  # type: ignore[import-untyped]  # approved wheel has no typing marker
from scipy.optimize import Bounds, minimize, lsq_linear  # type: ignore[import-untyped]
from mathagent.core.lp_types import FloatArray, Diagnostic, Issue, Metrics, SolveOptions
from mathagent.core.nonlinear_types import (
    NonlinearProblem,
    NonlinearOptions,
    NonlinearSolution,
)
from ._model_data import deadline, tick, vector, bounds, ModelError, formula_issue
from .formula import Formula, FormulaError


def solve_nonlinear(
    p: NonlinearProblem, options: SolveOptions | None = None
) -> NonlinearSolution:
    start = perf_counter()
    metrics = Metrics(method="SLSQP", backend_version=scipy.__version__)
    field = "objective"
    solving = False
    try:
        end = deadline(options)
        config = (
            options if isinstance(options, NonlinearOptions) else NonlinearOptions()
        )
        if (
            not isinstance(config.max_iterations, int)
            or config.max_iterations < 1
            or not np.isfinite(config.ftol)
            or config.ftol <= 0
        ):
            raise ModelError("options", "迭代数及容差必须为正")
        names = tuple(v.id for v in p.variables)
        lo, hi = bounds(p.variables)
        initial = vector(p.initial, "initial")
        if initial.shape != lo.shape or np.any((initial < lo) | (initial > hi)):
            raise ModelError("initial", "初值维度或边界无效")
        if p.direction not in ("min", "max"):
            raise ModelError("direction", "方向无效")
        if len({c.id for c in p.constraints}) != len(p.constraints):
            raise ModelError("constraints", "约束 ID 重复")
        expressions = [Formula.compile(p.objective, names)]
        labels = ["objective"]
        for c in p.constraints:
            if not c.id or c.sense not in ("<=", ">=", "=") or not np.isfinite(c.rhs):
                raise ModelError("constraints", "约束无效", entity_id=c.id)
            field = c.id
            expressions.append(Formula.compile(c.formula, names))
            labels.append(c.id)
        free = lo < hi
        sign = 1 if p.direction == "min" else -1
        cache: dict[int, tuple[FloatArray, float, FloatArray]] = {}

        def evaluate(i: int, z: FloatArray) -> tuple[float, FloatArray]:
            nonlocal field
            tick(end)
            entry = cache.get(i)
            if entry is not None and np.array_equal(entry[0], z):
                return entry[1], entry[2]
            x = initial.copy()
            x[free] = z
            field = labels[i]
            value, grad = expressions[i].evaluate(
                dict(zip(names, x, strict=True)), differentiate=names
            )
            out = float(value), grad[free]
            cache[i] = (z.copy(), *out)
            return out

        def objective(z: FloatArray) -> tuple[float, FloatArray]:
            val, grad = evaluate(0, z)
            return sign * val, sign * grad

        def constraint_value(z: FloatArray, i: int, k: int) -> float:
            return k * (evaluate(i, z)[0] - p.constraints[i - 1].rhs)

        def constraint_grad(z: FloatArray, i: int, k: int) -> FloatArray:
            return k * evaluate(i, z)[1]

        constraints = [
            dict(
                type="eq" if c.sense == "=" else "ineq",
                fun=constraint_value,
                jac=constraint_grad,
                args=(i, -1 if c.sense == "<=" else 1),
            )
            for i, c in enumerate(p.constraints, 1)
        ]
        z = initial[free]
        for i in range(len(expressions)):
            evaluate(i, z)
        begin = perf_counter()
        metrics = replace(metrics, compile_seconds=begin - start)
        solving = True
        if z.size:
            raw = minimize(
                objective,
                z,
                jac=True,
                bounds=Bounds(lo[free], hi[free]),
                constraints=constraints,
                method="SLSQP",
                options={"ftol": config.ftol, "maxiter": config.max_iterations},
            )
            metrics = replace(
                metrics,
                solve_seconds=perf_counter() - begin,
                iterations=raw.nit,
                raw_status=raw.status,
                raw_message=str(raw.message),
            )
            if not raw.success:
                return NonlinearSolution(
                    "limit_reached" if raw.status == 9 else "numerical_failure",
                    metrics,
                    issues=(Issue("backend", "SLSQP", str(raw.message)),),
                )
            z = vector(raw.x, "backend.x")
            if z.shape != (int(free.sum()),):
                raise ValueError("后端候选维度错误")
            raw_fun = float(raw.fun)
        else:
            raw_fun = objective(z)[0]
        check = perf_counter()
        cache.clear()
        actual, g = objective(z)
        if not np.isclose(actual, raw_fun, atol=1e-9, rtol=1e-7):
            raise ValueError("后端目标与复算不符")
        rows: list[Diagnostic] = []
        equality: list[FloatArray] = []
        active: list[FloatArray] = []
        for i, c in enumerate(p.constraints, 1):
            val, j = evaluate(i, z)
            diff = val - c.rhs
            slack = None if c.sense == "=" else (-diff if c.sense == "<=" else diff)
            violation = abs(diff) if slack is None else max(0.0, -slack)
            tol = 1e-8 + 1e-7 * max(abs(val), abs(c.rhs))
            rows.append(
                Diagnostic(
                    c.id,
                    "constraint",
                    c.unit,
                    val,
                    c.rhs,
                    slack,
                    diff if slack is None else None,
                    violation,
                    tol,
                )
            )
            if slack is None:
                equality.append(j)
            elif slack <= tol:
                active.append(j if c.sense == "<=" else -j)
        full = initial.copy()
        full[free] = z
        indices = np.cumsum(free) - 1
        for i, v in enumerate(p.variables):
            for lower, limit in ((True, lo[i]), (False, hi[i])):
                if not np.isfinite(limit):
                    continue
                slack = float(full[i] - limit if lower else limit - full[i])
                tol = 1e-8 + 1e-7 * max(abs(full[i]), abs(limit))
                rows.append(
                    Diagnostic(
                        v.id,
                        "lower_bound" if lower else "upper_bound",
                        v.unit,
                        float(full[i]),
                        float(limit),
                        slack,
                        None,
                        max(0.0, -slack),
                        tol,
                    )
                )
                if free[i] and slack <= tol:
                    j = np.zeros_like(z)
                    j[indices[i]] = -1 if lower else 1
                    active.append(j)
        bad = tuple(
            Issue("violation", r.kind, "回验违反限制", entity_id=r.entity_id)
            for r in rows
            if r.violation > r.tolerance
        )
        if bad:
            return NonlinearSolution(
                "numerical_failure", metrics, diagnostics=tuple(rows), issues=bad
            )
        if z.size and (active or equality):
            normals = np.array(equality + active).T
            multipliers = lsq_linear(
                normals,
                -g,
                bounds=(
                    np.r_[np.full(len(equality), -np.inf), np.zeros(len(active))],
                    np.inf,
                ),
                method="bvls",
            ).x
            residual = g + normals @ multipliers
        else:
            residual = g
        error = float(np.max(np.abs(residual), initial=0.0))
        tick(end)
        metrics = replace(metrics, verify_seconds=perf_counter() - check)
        if not np.isfinite(error) or error > 1e-5 * (
            1 + np.max(np.abs(g), initial=0.0)
        ):
            return NonlinearSolution(
                "numerical_failure",
                metrics,
                diagnostics=tuple(rows),
                stationarity_error=error,
                issues=(Issue("stationarity", "backend.x", "候选未通过一阶条件"),),
            )
        return NonlinearSolution(
            "local_converged",
            metrics,
            dict(zip(names, full.tolist(), strict=True)),
            actual * sign,
            p.objective_unit,
            tuple(rows),
            error,
        )
    except TimeoutError as exc:
        return NonlinearSolution(
            "limit_reached",
            metrics,
            issues=(Issue("deadline", "time_limit_seconds", str(exc)),),
        )
    except (ValueError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        issue = (
            exc.issue
            if isinstance(exc, ModelError)
            else formula_issue(exc, field)
            if isinstance(exc, FormulaError)
            else Issue("numerics", field, str(exc))
        )
        return NonlinearSolution(
            "numerical_failure" if solving else "invalid_input",
            metrics,
            issues=(issue,),
        )
