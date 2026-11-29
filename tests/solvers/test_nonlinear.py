from dataclasses import replace
import pickle
import numpy as np
import pytest
from scipy.optimize import OptimizeResult
from mathagent.core.lp_types import Variable, SolveOptions
from mathagent.core.nonlinear_types import (
    FormulaConstraint,
    NonlinearProblem,
    NonlinearOptions,
)
from mathagent.solvers import solve, nonlinear
from mathagent.solvers.formula import Formula, FormulaError


def circle():
    return NonlinearProblem(
        (Variable("甲", upper=2), Variable("乙", upper=2)),
        [0.4, 0.4],
        "甲+乙",
        (FormulaConstraint("圆", "甲**2+乙**2", "<=", 1),),
        "max",
    )


def test_circle():
    r = solve(pickle.loads(pickle.dumps(circle())))
    assert r.solve_status == "local_converged" and r.objective == pytest.approx(2**0.5)
    assert list(r.values.values()) == pytest.approx([2**-0.5] * 2)
    assert r.stationarity_error < 1e-5


def test_equality_and_lower():
    p = replace(
        circle(),
        objective="(甲-2)**2+(乙-1)**2",
        direction="min",
        constraints=(
            FormulaConstraint("sum", "甲+乙", "=", 1),
            FormulaConstraint("min", "甲", ">=", 0.2),
        ),
    )
    assert list(solve(p).values.values()) == pytest.approx([1, 0], abs=1e-7)


@pytest.mark.parametrize("initial", [-0.8, 0.8])
def test_double_well(initial):
    p = NonlinearProblem((Variable("x", lower=-2, upper=2),), [initial], "(x**2-1)**2")
    assert solve(p).values["x"] == pytest.approx(np.sign(initial), abs=1e-5)


def test_fixed():
    p = NonlinearProblem((Variable("x", lower=2, upper=2),), [2], "x**2")
    assert solve(p).objective == pytest.approx(4)
    assert solve(
        replace(p, constraints=(FormulaConstraint("bad", "x", "=", 0),))
    ).diagnostics[0].violation == pytest.approx(2)


@pytest.mark.parametrize(
    "updates",
    [
        {"direction": "bad"},
        {"initial": [-1, 2]},
        {"initial": [1]},
        {"objective": "log(甲-4)"},
        {"constraints": (FormulaConstraint("r", "甲", "=", 0),) * 2},
        {"constraints": (FormulaConstraint("r", "1", "<", 0),)},
        {"variables": (Variable("x"), Variable("x"))},
        {"variables": (Variable("x", lower=3, upper=1), Variable("乙"))},
    ],
)
def test_invalid(updates):
    assert solve(replace(circle(), **updates)).solve_status == "invalid_input"


def test_limits():
    assert solve(circle(), SolveOptions(1e-15)).solve_status == "limit_reached"
    assert (
        solve(circle(), NonlinearOptions(max_iterations=1)).solve_status
        == "limit_reached"
    )
    assert solve(circle(), NonlinearOptions(ftol=0)).solve_status == "invalid_input"


@pytest.mark.parametrize(
    "candidate,fun,issue",
    [([0, 0], 0, "stationarity"), ([1, 1], -2, "violation"), ([0, 0], -1, "numerics")],
)
def test_false_success(monkeypatch, candidate, fun, issue):
    monkeypatch.setattr(
        nonlinear,
        "minimize",
        lambda *a, **kw: OptimizeResult(
            success=True, status=0, nit=0, message="ok", x=candidate, fun=fun
        ),
    )
    r = solve(circle())
    assert r.solve_status == "numerical_failure" and r.issues[0].code == issue


@pytest.mark.parametrize(
    "source",
    [
        "x.real",
        "x[0]",
        "x//2",
        "x**x",
        "unknown",
        "log(x,1)",
        "x+",
        "1e400",
        "x\n",
        "x**1000001",
    ],
)
def test_grammar(source):
    with pytest.raises(FormulaError):
        Formula.compile(source, ("x",))


def test_derivatives():
    f = Formula.compile("-sin(x)+cos(x)+log(x)+exp(x)/x+x**-1+2*x+x**0", ("x",))
    x = np.array([1.0, 2.0])
    value, j = f.evaluate({"x": x}, differentiate=("x",))
    assert np.isfinite(value).all()
    np.testing.assert_allclose(
        j[:, 0],
        -np.cos(x) - np.sin(x) + 1 / x + np.exp(x) * (x - 1) / x**2 - 1 / x**2 + 2,
    )
    with pytest.raises(FormulaError):
        f.evaluate({}, differentiate=())
    with pytest.raises(FormulaError):
        Formula.compile("sin", ("sin",))
