"""Weighted one-dimensional curve fits with explicit parameter coordinates."""

from __future__ import annotations
from dataclasses import replace
from time import perf_counter
import numpy as np
from numpy.polynomial import Polynomial
import scipy  # type: ignore[import-untyped]  # approved wheels have no type metadata
from scipy.optimize import least_squares  # type: ignore[import-untyped]
from mathagent.core.lp_types import FloatArray, Variable, Issue, Metrics, SolveOptions
from mathagent.core.fit_types import CurveFitProblem, FitSolution
from ._model_data import deadline, tick, vector, bounds, ModelError, formula_issue
from .formula import Formula, FormulaError


def solve_fit(p: CurveFitProblem, options: SolveOptions | None = None) -> FitSolution:
    start = perf_counter()
    metrics = Metrics(method="SVD", backend_version=scipy.__version__)
    solving = False
    try:
        end = deadline(options)
        x, y = vector(p.x, "x"), vector(p.y, "y")
        if x.size == 0 or x.shape != y.shape:
            raise ModelError("y", "样本不能为空且长度必须一致")
        weights = np.ones_like(x) if p.weights is None else vector(p.weights, "weights")
        if weights.shape != x.shape:
            raise ModelError("weights", "权重长度不符")
        if np.any(weights < 0):
            raise ModelError(
                "weights", "权重必须非负", row=int(np.flatnonzero(weights < 0)[0])
            )
        use = weights > 0
        if not use.any():
            raise ModelError("weights", "至少需要一个有效样本")
        w = np.sqrt(weights[use])
        if p.model == "polynomial":
            if (
                not isinstance(p.degree, int)
                or isinstance(p.degree, bool)
                or not 0 <= p.degree < min(257, int(use.sum()) + 1)
            ):
                raise ModelError(
                    "degree", "多项式阶数必须在有效样本支持范围内且不超过 256"
                )
            names = tuple(f"c{i}" for i in range(p.degree + 1))
        elif p.model == "exponential":
            names = ("a", "b")
        elif p.model == "custom":
            names = tuple(v.id for v in p.parameters)
        else:
            raise ModelError("model", "未知拟合模型")
        variables = p.parameters or tuple(Variable(n, lower=None) for n in names)
        if tuple(v.id for v in variables) != names or "x" in names:
            raise ModelError("parameters", "参数名称或顺序不符")
        lo, hi = bounds(variables)
        initial = (
            np.clip(np.zeros(len(names)), lo, hi)
            if p.initial is None
            else vector(p.initial, "initial")
        )
        if initial.shape != lo.shape or np.any((initial < lo) | (initial > hi)):
            raise ModelError("initial", "初值的形状或边界无效")
        free = lo < hi
        warnings: list[str] = []
        backend_rss: float | None = None
        if (
            p.model == "polynomial"
            and np.all(np.isneginf(lo))
            and np.all(np.isposinf(hi))
        ):
            begin = perf_counter()
            solving = True
            center = float(np.min(x[use]) * 0.5 + np.max(x[use]) * 0.5)
            span = float(np.max(np.abs(x[use] - center))) or 1.0
            design = np.polynomial.polynomial.polyvander(  # type: ignore[no-untyped-call]  # NumPy 1.26 lacks polynomial stubs.
                (x[use] - center) / span, p.degree
            )
            tick(end)
            coef, _, rank0, singular = np.linalg.lstsq(
                design * w[:, None], y[use] * w, rcond=None
            )
            rank = int(rank0)
            stable = Polynomial(coef)
            converted = stable(Polynomial([-center / span, 1 / span])).coef
            params = np.zeros(len(names))
            params[: len(converted)] = converted
            predictions = stable((x - center) / span)
            iterations = None
            method = "SVD"
        else:
            if p.initial is None:
                initial = np.clip(np.ones(len(names)), lo, hi)
                if p.model == "exponential":
                    initial[1] = np.clip(0.0, lo[1], hi[1])
                finite = np.isfinite(lo) & np.isfinite(hi)
                initial[finite] = lo[finite] * 0.5 + hi[finite] * 0.5
            formula = (
                None
                if p.model == "polynomial"
                else Formula.compile(
                    "a*exp(b*x)" if p.model == "exponential" else p.formula,
                    ("x", *names),
                )
            )

            def evaluate(
                z: FloatArray, samples: FloatArray
            ) -> tuple[FloatArray, FloatArray]:
                tick(end)
                all_params = initial.copy()
                all_params[free] = z
                if formula is None:
                    design = np.polynomial.polynomial.polyvander(samples, p.degree)  # type: ignore[no-untyped-call]  # NumPy 1.26 lacks polynomial stubs.
                    return design @ all_params, design[:, free]
                env: dict[str, float | FloatArray] = dict(
                    zip(names, all_params.tolist(), strict=True)
                )
                env["x"] = samples
                return formula.evaluate(
                    env,
                    differentiate=tuple(
                        n for n, flag in zip(names, free, strict=True) if flag
                    ),
                )

            samples = x[use]
            observed = y[use]
            cache_z: FloatArray | None = None
            cache_value: tuple[FloatArray, FloatArray]

            def weighted(z: FloatArray) -> tuple[FloatArray, FloatArray]:
                nonlocal cache_z, cache_value
                tick(end)
                if cache_z is None or not np.array_equal(cache_z, z):
                    values, jac = evaluate(z, samples)
                    cache_value = ((values - observed) * w, jac * w[:, None])
                    cache_z = z.copy()
                return cache_value

            weighted(initial[free])
            begin = perf_counter()
            solving = True
            params = initial.copy()
            iterations = 0
            if free.any():
                raw = least_squares(
                    lambda z: weighted(z)[0],
                    params[free],
                    jac=lambda z: weighted(z)[1],
                    bounds=(lo[free], hi[free]),
                    method="trf",
                )
                if not raw.success:
                    return FitSolution(
                        "limit_reached" if raw.status == 0 else "numerical_failure",
                        replace(
                            metrics,
                            method="trf",
                            iterations=raw.nfev,
                            raw_message=str(raw.message),
                        ),
                        issues=(Issue("backend", "trf", str(raw.message)),),
                    )
                if np.shape(raw.x) != (int(free.sum()),):
                    raise ValueError("后端参数个数错误")
                params[free] = raw.x
                backend_rss = 2 * float(raw.cost)
                iterations = int(raw.nfev)
            predictions, jac = evaluate(params[free], x)
            if np.any((params < lo) | (params > hi)):
                raise ValueError("复验发现参数越界")
            singular = (
                np.linalg.svd(jac[use] * w[:, None], compute_uv=False)
                if free.any()
                else np.empty(0)
            )
            rank = int(
                np.sum(
                    singular
                    > np.finfo(float).eps
                    * max(samples.size, int(free.sum()))
                    * singular.max(initial=0.0)
                )
            )
            method = "trf"
        checked = perf_counter()
        residuals = y - predictions
        weighted_errors = residuals[use] * w
        rss = float(residuals[use] @ residuals[use])
        wrss = float(weighted_errors @ weighted_errors)
        if backend_rss is not None and not np.isclose(
            wrss, backend_rss, rtol=1e-7, atol=1e-12
        ):
            raise ValueError("复算的加权 RSS 与后端不符")
        if (
            not np.isfinite(params).all()
            or not np.isfinite(residuals).all()
            or not np.isfinite([rss, wrss]).all()
        ):
            raise ValueError("结果或残差超出数值范围")
        if rank < free.sum():
            warnings.append("rank_deficient")
        elif singular.size and singular[-1] < singular[0] * 1e-8:
            warnings.append("ill_conditioned")
        tick(end)
        metrics = replace(
            metrics,
            method=method,
            iterations=iterations,
            compile_seconds=begin - start,
            solve_seconds=checked - begin,
            verify_seconds=perf_counter() - checked,
        )
        return FitSolution(
            "fitted",
            metrics,
            dict(zip(names, params.tolist(), strict=True)),
            predictions,
            residuals,
            rss,
            wrss,
            rank,
            int(use.sum()) - rank,
            tuple(np.flatnonzero(use).tolist()),
            tuple(warnings),
        )
    except TimeoutError as exc:
        return FitSolution(
            "limit_reached",
            metrics,
            issues=(Issue("deadline", "time_limit_seconds", str(exc)),),
        )
    except (ValueError, TypeError, ArithmeticError, np.linalg.LinAlgError) as exc:
        issue = (
            exc.issue
            if isinstance(exc, ModelError)
            else formula_issue(exc, "formula")
            if isinstance(exc, FormulaError)
            else Issue("numerics", "fit", str(exc))
        )
        return FitSolution(
            "numerical_failure" if solving else "invalid_input",
            metrics,
            issues=(issue,),
        )
