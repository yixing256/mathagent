from dataclasses import replace
import pickle
import numpy as np
import pytest
from scipy.optimize import OptimizeResult
from mathagent.core.fit_types import CurveFitProblem
from mathagent.core.lp_types import Variable, SolveOptions
from mathagent.solvers import solve, curve_fit


def test_m11():
    r = solve(CurveFitProblem([0, 1, 2, 3], [1, 3, 5, 7]))
    assert r.solve_status == "fitted" and r.parameters == pytest.approx(
        {"c0": 1, "c1": 2}
    )
    assert r.dof == 2 and r.rss == pytest.approx(0)
    np.testing.assert_allclose(r.residuals, 0, atol=1e-12)


def test_weighted_noisy():
    r = solve(CurveFitProblem([0, 1, 2, 3], [0, 1, 0, 999], weights=[1, 2, 1, 0]))
    assert r.parameters == pytest.approx({"c0": 0.5, "c1": 0})
    assert r.sample_indices == (0, 1, 2)
    assert (r.rss, r.weighted_rss, r.dof) == pytest.approx((0.75, 1, 1))


def test_repeated_and_offset():
    assert "rank_deficient" in solve(CurveFitProblem([1, 1], [1, 3])).warnings
    x = 1e8 + np.arange(6.0)
    r = solve(CurveFitProblem(x, 1 + 2 * x))
    np.testing.assert_allclose(r.predictions, 1 + 2 * x, atol=1e-6)
    np.testing.assert_equal(x, 1e8 + np.arange(6.0))


@pytest.mark.parametrize("model", ["custom", "exponential"])
def test_nonlinear_fit(model):
    x = np.arange(6.0) / 5
    p = CurveFitProblem(
        x,
        3 * np.exp(-0.4 * x),
        model=model,
        formula="a*exp(b*x)",
        parameters=(Variable("a", lower=None), Variable("b", lower=None)),
    )
    r = solve(pickle.loads(pickle.dumps(p)))
    assert r.parameters == pytest.approx({"a": 3, "b": -0.4}, abs=1e-6)
    assert r.rank == 2 and r.dof == 4


def test_bounded_polynomial():
    p = CurveFitProblem(
        [0, 1, 2],
        [2, 4, 6],
        parameters=(Variable("c0", lower=2, upper=2), Variable("c1", lower=0, upper=1)),
    )
    r = solve(p)
    assert r.parameters == pytest.approx({"c0": 2, "c1": 1}, abs=1e-6)
    assert r.dof == 2
    fixed = replace(p, parameters=(p.parameters[0], Variable("c1", lower=1, upper=1)))
    assert solve(fixed).dof == 3


@pytest.mark.parametrize(
    "updates,field",
    [
        ({"weights": [-1, 1]}, "weights"),
        ({"weights": [1]}, "weights"),
        ({"weights": [0, 0]}, "weights"),
        ({"x": [0, np.nan]}, "x"),
        ({"y": []}, "y"),
        ({"model": "other"}, "model"),
        ({"degree": -1}, "degree"),
        ({"parameters": (Variable("x"),)}, "parameters"),
        ({"initial": [1]}, "initial"),
        (
            {"model": "custom", "formula": "blah", "parameters": (Variable("z"),)},
            "formula",
        ),
    ],
)
def test_invalid(updates, field):
    r = solve(replace(CurveFitProblem([1, 2], [1, 3]), **updates))
    assert r.solve_status == "invalid_input" and r.issues[0].field == field


def test_expired():
    assert (
        solve(CurveFitProblem([1, 2], [2, 3]), SolveOptions(1e-15)).solve_status
        == "limit_reached"
    )


@pytest.mark.parametrize(
    "success,cost,expected",
    [(False, 0, "limit_reached"), (True, 999, "numerical_failure")],
)
def test_fake_backend(monkeypatch, success, cost, expected):
    raw = OptimizeResult(
        success=success, status=0, message="limit", nfev=1, cost=cost, x=[0.0, 0.0]
    )
    monkeypatch.setattr(curve_fit, "least_squares", lambda *a, **kw: raw)
    assert (
        solve(CurveFitProblem([0, 1], [2, 3], model="exponential")).solve_status
        == expected
    )
