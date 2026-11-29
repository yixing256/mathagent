from dataclasses import replace
from itertools import product
import pickle
import numpy as np
import pytest
from scipy.optimize import OptimizeResult
from scipy.sparse import csr_matrix
from mathagent.core.lp_types import Problem, Variable, Constraint, SolveOptions
from mathagent.core.mip_types import MixedIntegerProblem
from mathagent.solvers import solve, mip


def model():
    return Problem(
        (Variable("x"), Variable("y")),
        [1, 1],
        [[2, 1], [1, 2]],
        (Constraint("a", "<="), Constraint("b", "<=")),
        [4, 4],
        "max",
    )


@pytest.mark.parametrize("sparse", [False, True])
def test_integer_gap(sparse):
    p = model()
    if sparse:
        p = replace(p, matrix=csr_matrix(p.matrix))
    assert solve(p).objective == pytest.approx(8 / 3)
    r = solve(pickle.loads(pickle.dumps(MixedIntegerProblem(p, ("y", "x")))))
    assert r.objective == pytest.approx(2)
    assert r.absolute_gap == pytest.approx(0)
    assert solve(MixedIntegerProblem(p, ("x",))).objective == pytest.approx(2.5)


def test_knapsack_permutation():
    weights = [4, 2, 3]
    profits = [7, 4, 5]
    p = Problem(
        tuple(Variable(s) for s in "cab"),
        profits,
        [weights],
        (Constraint("w", "<="),),
        [5],
        "max",
        7,
    )
    expected = max(
        7 + np.dot(x, profits)
        for x in product(range(2), repeat=3)
        if np.dot(x, weights) <= 5
    )
    assert solve(
        MixedIntegerProblem(p, binary_ids=("a", "b", "c"))
    ).objective == pytest.approx(expected)


@pytest.mark.parametrize(
    "ids,lb,ub,status",
    [
        (("q",), 0, 2, "invalid_input"),
        (("x", "x"), 0, 2, "invalid_input"),
        (("x",), 0.1, 0.8, "infeasible"),
        (("x",), -1.9, -0.1, "optimal"),
    ],
)
def test_domains(ids, lb, ub, status):
    p = Problem((Variable("x", lower=lb, upper=ub),), [1], [], (), [])
    r = solve(MixedIntegerProblem(p, ids))
    assert r.solve_status == status
    if status == "optimal":
        assert r.objective == pytest.approx(-1)


@pytest.mark.parametrize(
    "code,x,expected",
    [
        (1, None, "limit_reached"),
        (1, [2.0, 0.0], "limit_reached"),
        (0, [1.3, 1.3], "numerical_failure"),
        (0, [5.0, 0.0], "numerical_failure"),
        (0, None, "numerical_failure"),
    ],
)
def test_candidate(monkeypatch, code, x, expected):
    raw = OptimizeResult(
        status=code,
        success=code == 0,
        message="test",
        x=x,
        fun=-2.0,
        mip_dual_bound=-2.5,
    )
    monkeypatch.setattr(mip, "milp", lambda *args, **kwargs: raw)
    r = solve(MixedIntegerProblem(replace(model(), constant=7), ("x", "y")))
    assert r.solve_status == expected and r.objective is None
    if x is not None and code == 1:
        assert r.incumbent.objective == pytest.approx(9)
        assert r.dual_bound == pytest.approx(9.5)
        assert r.absolute_gap == pytest.approx(0.5)
    else:
        assert r.incumbent is None


def test_options_and_equality():
    p = Problem((Variable("x"),), [1], [[1]], (Constraint("eq", "="),), [1])
    assert solve(MixedIntegerProblem(p, ("x",))).objective == pytest.approx(1)
    assert (
        solve(MixedIntegerProblem(p), SolveOptions(-1)).solve_status == "invalid_input"
    )
