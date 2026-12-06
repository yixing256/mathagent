"""Run with python -m tests.regression.benchmark_extensions from the checkout."""

import json
from statistics import median
from time import perf_counter

import numpy as np
from mathagent.core.fit_types import CurveFitProblem
from mathagent.core.lp_types import Constraint, Problem, Variable
from mathagent.core.mip_types import MixedIntegerProblem
from mathagent.core.nonlinear_types import NonlinearProblem
from mathagent.solvers import solve


def knapsack():
    i = np.arange(80)
    weights = (7 * i) % 39 + 1
    values = (11 * i) % 61 + 1
    capacity = 307
    dp = np.zeros(capacity + 1, dtype=int)
    for weight, value in zip(weights, values, strict=True):
        dp[weight:] = np.maximum(dp[weight:], dp[:-weight] + value)
    names = tuple(f"v{k}" for k in i)
    p = Problem(
        tuple(Variable(name) for name in names),
        values,
        weights[None, :],
        (Constraint("capacity", "<="),),
        [capacity],
        "max",
    )
    return MixedIntegerProblem(p, binary_ids=names), int(dp[-1])


def workloads():
    p, expected = knapsack()
    yield (
        "80-item knapsack",
        p,
        lambda r: (abs(r.objective - expected), r.node_count, "nodes"),
    )
    names = tuple(f"x{i}" for i in range(100))
    nlp = NonlinearProblem(
        tuple(Variable(n) for n in names),
        np.zeros(100),
        "+".join(f"({n}-1)**2" for n in names),
    )
    yield (
        "100-variable quadratic",
        nlp,
        lambda r: (
            max(abs(v - 1) for v in r.values.values()),
            r.metrics.iterations,
            "iterations",
        ),
    )
    x = np.linspace(-2, 2, 50_000)
    fit = CurveFitProblem(x, 2 * np.exp(-0.4 * x), model="exponential")
    yield (
        "50000-sample exponential",
        fit,
        lambda r: (
            max(abs(r.parameters["a"] - 2), abs(r.parameters["b"] + 0.4)),
            r.metrics.iterations,
            "function_evaluations",
        ),
    )


def main():
    records = []
    for name, problem, measure in workloads():
        times = []
        errors = []
        counts = []
        for i in range(6):
            start = perf_counter()
            r = solve(problem)
            elapsed = 1000 * (perf_counter() - start)
            assert str(r.solve_status) in {
                "optimal",
                "local_converged",
                "fitted",
            }, r.issues
            error, count, unit = measure(r)
            assert error < 1e-6, (name, error)
            if i:
                times.append(elapsed)
                errors.append(error)
                counts.append(count)
        records.append(
            dict(
                model=name,
                median_ms=median(times),
                max_error=max(errors),
                metric=unit,
                median_count=median(counts),
            )
        )
    print(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
