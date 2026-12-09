"""Contract tests for safe model/result serialization."""

from __future__ import annotations

from copy import deepcopy

import numpy as np
import pytest
from mathagent.core.fit_types import CurveFitProblem, FitSolution
from mathagent.core.lp_types import (
    Constraint,
    Metrics,
    Problem,
    Solution,
    SolveOptions,
    SolveStatus,
    Variable,
)
from mathagent.core.mip_types import (
    Incumbent,
    MixedIntegerProblem,
    MixedIntegerSolution,
)
from mathagent.core.nonlinear_types import (
    FormulaConstraint,
    NonlinearOptions,
    NonlinearProblem,
    NonlinearSolution,
)
from mathagent.services.model_codec import (
    ModelCodecError,
    decode_model,
    decode_options,
    decode_solution,
    encode_model,
    encode_options,
    encode_solution,
)
from scipy.sparse import csr_matrix


def _metrics() -> Metrics:
    return Metrics(
        compile_seconds=0.1,
        solve_seconds=0.2,
        verify_seconds=0.3,
        iterations=4,
        backend_version="test",
        method="highs-ds",
        raw_status=0,
        raw_message="ok",
    )


def test_linear_model_round_trip_keeps_sparse_storage_and_order() -> None:
    model = Problem(
        variables=(Variable("乙", "件", 0, 8), Variable("甲", "箱", 1, None)),
        objective=np.array([2.5, 3.5]),
        matrix=csr_matrix([[1.0, 0.0], [0.0, 2.0]]),
        constraints=(Constraint("a", "<=", "小时"), Constraint("b", ">=", "人")),
        rhs=np.array([4.0, 6.0]),
        direction="max",
        constant=1.25,
        objective_unit="元",
    )

    decoded = decode_model(encode_model(model))

    assert isinstance(decoded, Problem)
    assert tuple(variable.id for variable in decoded.variables) == ("乙", "甲")
    np.testing.assert_allclose(decoded.objective, model.objective)
    np.testing.assert_allclose(decoded.matrix.toarray(), model.matrix.toarray())
    np.testing.assert_allclose(decoded.rhs, model.rhs)
    assert decoded.constant == 1.25


def test_all_four_model_and_solution_families_round_trip() -> None:
    linear = Problem(
        variables=(Variable("x"),),
        objective=np.array([1.0]),
        matrix=np.array([[1.0]]),
        constraints=(Constraint("c", "<="),),
        rhs=np.array([2.0]),
    )
    mip = MixedIntegerProblem(linear, integer_ids=("x",), binary_ids=())
    nonlinear = NonlinearProblem(
        variables=(Variable("x"),),
        initial=np.array([1.0]),
        objective="x**2",
        constraints=(FormulaConstraint("c", "x", ">=", 0.0),),
    )
    fit = CurveFitProblem(
        x=np.array([0.0, 1.0, 2.0]),
        y=np.array([1.0, 3.0, 5.0]),
        degree=1,
        parameters=(Variable("a"), Variable("b")),
    )

    assert isinstance(decode_model(encode_model(linear)), Problem)
    assert isinstance(decode_model(encode_model(mip)), MixedIntegerProblem)
    assert isinstance(decode_model(encode_model(nonlinear)), NonlinearProblem)
    assert isinstance(decode_model(encode_model(fit)), CurveFitProblem)

    linear_solution = Solution(
        SolveStatus.OPTIMAL,
        _metrics(),
        values={"x": 2.0},
        objective=2.0,
        objective_unit="元",
    )
    mip_solution = MixedIntegerSolution(
        SolveStatus.OPTIMAL,
        _metrics(),
        values={"x": 2.0},
        objective=2.0,
        incumbent=Incumbent({"x": 2.0}, 2.0),
        dual_bound=2.0,
        absolute_gap=0.0,
        mip_gap=0.0,
        node_count=1,
    )
    nonlinear_solution = NonlinearSolution(
        "local_converged",
        _metrics(),
        values={"x": 3.0},
        objective=9.0,
        stationarity_error=1e-8,
    )
    fit_solution = FitSolution(
        "fitted",
        _metrics(),
        parameters={"a": 2.0, "b": 1.0},
        predictions=np.array([1.0, 3.0, 5.0]),
        residuals=np.array([0.0, 0.0, 0.0]),
        rss=0.0,
        rank=2,
        dof=1,
        sample_indices=(0, 1, 2),
    )

    assert isinstance(decode_solution(encode_solution(linear_solution)), Solution)
    decoded_mip = decode_solution(encode_solution(mip_solution))
    assert isinstance(decoded_mip, MixedIntegerSolution)
    assert decoded_mip.incumbent == Incumbent({"x": 2.0}, 2.0)
    decoded_nonlinear = decode_solution(encode_solution(nonlinear_solution))
    assert isinstance(decoded_nonlinear, NonlinearSolution)
    assert decoded_nonlinear.stationarity_error == 1e-8
    decoded_fit = decode_solution(encode_solution(fit_solution))
    assert isinstance(decoded_fit, FitSolution)
    np.testing.assert_allclose(decoded_fit.predictions, fit_solution.predictions)


def test_options_round_trip() -> None:
    linear = decode_options(encode_options(SolveOptions(2.5)))
    nonlinear = decode_options(encode_options(NonlinearOptions(3.5, max_iterations=20, ftol=1e-10)))
    assert linear == SolveOptions(2.5)
    assert nonlinear == NonlinearOptions(3.5, max_iterations=20, ftol=1e-10)


def test_codec_rejects_non_finite_and_shape_mismatch() -> None:
    invalid = Problem(
        variables=(Variable("x"),),
        objective=np.array([float("nan")]),
        matrix=np.array([[1.0]]),
        constraints=(Constraint("c", "<="),),
        rhs=np.array([1.0]),
    )
    with pytest.raises(ModelCodecError):
        encode_model(invalid)

    valid = Problem(
        variables=(Variable("x"),),
        objective=np.array([1.0]),
        matrix=np.array([[1.0]]),
        constraints=(Constraint("c", "<="),),
        rhs=np.array([1.0]),
    )
    payload = deepcopy(encode_model(valid))
    objective = payload["objective"]
    assert isinstance(objective, dict)
    objective["shape"] = [2]
    with pytest.raises(ModelCodecError):
        decode_model(payload)


def test_codec_rejects_unknown_version_and_kind() -> None:
    payload = encode_model(
        Problem(
            variables=(Variable("x"),),
            objective=np.array([1.0]),
            matrix=np.array([[1.0]]),
            constraints=(Constraint("c", "<="),),
            rhs=np.array([1.0]),
        )
    )
    payload["schema_version"] = 99
    with pytest.raises(ModelCodecError):
        decode_model(payload)

    payload["schema_version"] = 1
    payload["kind"] = "arbitrary_python_class"
    with pytest.raises(ModelCodecError):
        decode_model(payload)
