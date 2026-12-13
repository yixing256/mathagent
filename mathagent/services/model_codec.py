"""Versioned, JSON-safe codecs for solver inputs and outputs.

The worker process is the only place where serialized data becomes concrete
solver dataclasses. No pickle or class-name based object construction is used.
"""

from __future__ import annotations

from math import isfinite
from numbers import Integral, Real
from typing import Literal, TypeAlias, cast

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import sparse  # type: ignore[import-untyped]  # SciPy lacks stubs here.

from mathagent.core.contracts import JsonObject, JsonValue
from mathagent.core.contracts import Problem as NamedProblem
from mathagent.core.dynamic_types import DynamicModel, TimeResponse
from mathagent.core.fit_types import CurveFitProblem, FitSolution
from mathagent.core.lp_types import (
    Constraint,
    Diagnostic,
    Issue,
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

MODEL_CODEC_VERSION = 1

Model: TypeAlias = Problem | MixedIntegerProblem | NonlinearProblem | CurveFitProblem | DynamicModel
ModelInput: TypeAlias = Model | NamedProblem
AnySolution: TypeAlias = (
    Solution | MixedIntegerSolution | NonlinearSolution | FitSolution | TimeResponse
)
AnyOptions: TypeAlias = SolveOptions | NonlinearOptions
ConstraintSense: TypeAlias = Literal["<=", ">=", "="]


class ModelCodecError(ValueError):
    """Raised when a serialized model or result violates the codec contract."""


def _field(value: object, *, field: str) -> object:
    if not isinstance(value, dict):
        raise ModelCodecError(f"{field} 必须是 JSON 对象")
    return value


def _required(mapping: object, key: str, *, field: str) -> object:
    obj = _field(mapping, field=field)
    assert isinstance(obj, dict)
    if key not in obj:
        raise ModelCodecError(f"{field}.{key} 缺失")
    return obj[key]


def _optional(mapping: object, key: str, default: object) -> object:
    obj = _field(mapping, field="对象")
    assert isinstance(obj, dict)
    return obj.get(key, default)


def _text(value: object, *, field: str) -> str:
    if not isinstance(value, str):
        raise ModelCodecError(f"{field} 必须是字符串")
    return value


def _optional_text(value: object, *, field: str) -> str | None:
    if value is None:
        return None
    return _text(value, field=field)


def _integer(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ModelCodecError(f"{field} 必须是整数")
    return int(value)


def _optional_integer(value: object, *, field: str) -> int | None:
    if value is None:
        return None
    return _integer(value, field=field)


def _number(value: object, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ModelCodecError(f"{field} 必须是有限数值")
    number = float(value)
    if not isfinite(number):
        raise ModelCodecError(f"{field} 必须是有限数值")
    return number


def _optional_number(value: object, *, field: str) -> float | None:
    if value is None:
        return None
    return _number(value, field=field)


def _json_number(value: int | float, *, field: str) -> int | float:
    if isinstance(value, bool):
        raise ModelCodecError(f"{field} 不能是布尔值")
    if isinstance(value, int):
        return value
    number = float(value)
    if not isfinite(number):
        raise ModelCodecError(f"{field} 必须是有限数值")
    return number


def _json_data(value: object, *, field: str = "数组") -> JsonValue:
    if value is None or isinstance(value, str | bool | int):
        return cast(JsonValue, value)
    if isinstance(value, float):
        return _json_number(value, field=field)
    if isinstance(value, list | tuple):
        return [_json_data(item, field=field) for item in value]
    raise ModelCodecError(f"{field} 含有不能保存的数值类型")


def _encode_array(value: ArrayLike, *, field: str, ndim: int) -> JsonObject:
    try:
        array = np.asarray(value)
    except (TypeError, ValueError) as error:
        raise ModelCodecError(f"{field} 不是有效数组: {error}") from error
    if array.ndim != ndim:
        raise ModelCodecError(f"{field} 必须是 {ndim} 维数组")
    if array.dtype.kind not in "iuf":
        raise ModelCodecError(f"{field} 必须是实数值")
    if not bool(np.isfinite(array).all()):
        raise ModelCodecError(f"{field} 不能包含 NaN 或无穷大")
    return {
        "shape": [int(size) for size in array.shape],
        "data": _json_data(cast(object, array.tolist()), field=field),
    }


def _shape(value: object, *, ndim: int, field: str) -> tuple[int, ...]:
    if not isinstance(value, list) or len(value) != ndim:
        raise ModelCodecError(f"{field}.shape 必须是 {ndim} 个整数")
    return tuple(_integer(item, field=f"{field}.shape") for item in value)


def _decode_array(value: object, *, field: str, ndim: int) -> NDArray[np.float64]:
    shape = _shape(_required(value, "shape", field=field), ndim=ndim, field=field)
    data = _required(value, "data", field=field)
    try:
        array = np.asarray(data, dtype=np.float64)
    except (TypeError, ValueError) as error:
        raise ModelCodecError(f"{field}.data 不是数值数组") from error
    if array.shape != shape:
        raise ModelCodecError(f"{field}.shape 与 data 不一致")
    if not bool(np.isfinite(array).all()):
        raise ModelCodecError(f"{field} 不能包含 NaN 或无穷大")
    return array


def _encode_sparse(matrix: object, *, field: str) -> JsonObject:
    typed = cast(sparse.spmatrix | sparse.sparray, matrix)
    coo = typed.tocoo()
    if coo.ndim != 2:
        raise ModelCodecError(f"{field} 必须是二维矩阵")
    data = np.asarray(coo.data)
    if data.dtype.kind not in "iuf":
        raise ModelCodecError(f"{field} 必须是实数值")
    if not bool(np.isfinite(data).all()):
        raise ModelCodecError(f"{field} 不能包含 NaN 或无穷大")
    return {
        "storage": "coo",
        "shape": [int(size) for size in coo.shape],
        "row": [int(index) for index in coo.row.tolist()],
        "column": [int(index) for index in coo.col.tolist()],
        "data": _json_data(cast(object, data.tolist()), field=field),
    }


def _encode_matrix(value: object, *, field: str) -> JsonObject:
    if sparse.issparse(value):
        return _encode_sparse(value, field=field)
    return {"storage": "dense", **_encode_array(cast(ArrayLike, value), field=field, ndim=2)}


def _decode_sparse(value: object, *, field: str) -> sparse.csr_matrix:
    shape = _shape(_required(value, "shape", field=field), ndim=2, field=field)
    row = _decode_indices(_required(value, "row", field=field), field=f"{field}.row")
    column = _decode_indices(_required(value, "column", field=field), field=f"{field}.column")
    data_value = _required(value, "data", field=field)
    try:
        data = np.asarray(data_value, dtype=np.float64)
    except (TypeError, ValueError) as error:
        raise ModelCodecError(f"{field}.data 不是数值数组") from error
    if row.shape != data.shape or column.shape != data.shape:
        raise ModelCodecError(f"{field} 的 row、column、data 长度不一致")
    if any(index < 0 or index >= shape[0] for index in row):
        raise ModelCodecError(f"{field}.row 超出矩阵行范围")
    if any(index < 0 or index >= shape[1] for index in column):
        raise ModelCodecError(f"{field}.column 超出矩阵列范围")
    if not bool(np.isfinite(data).all()):
        raise ModelCodecError(f"{field} 不能包含 NaN 或无穷大")
    matrix = sparse.coo_matrix((data, (row, column)), shape=shape)
    return matrix.tocsr()


def _decode_matrix(value: object, *, field: str) -> ArrayLike | sparse.csr_matrix:
    storage = _text(_required(value, "storage", field=field), field=f"{field}.storage")
    if storage == "dense":
        return _decode_array(value, field=field, ndim=2)
    if storage == "coo":
        return _decode_sparse(value, field=field)
    raise ModelCodecError(f"{field}.storage 不受支持: {storage}")


def _encode_variable(variable: Variable) -> JsonObject:
    return {
        "id": variable.id,
        "unit": variable.unit,
        "lower": variable.lower,
        "upper": variable.upper,
    }


def _decode_variable(value: object, *, field: str) -> Variable:
    return Variable(
        id=_text(_required(value, "id", field=field), field=f"{field}.id"),
        unit=_text(_optional(value, "unit", ""), field=f"{field}.unit"),
        lower=_optional_number(_required(value, "lower", field=field), field=f"{field}.lower"),
        upper=_optional_number(_required(value, "upper", field=field), field=f"{field}.upper"),
    )


def _encode_constraint(constraint: Constraint) -> JsonObject:
    return {"id": constraint.id, "sense": constraint.sense, "unit": constraint.unit}


def _decode_sense(value: object, *, field: str) -> ConstraintSense:
    sense = _text(value, field=field)
    if sense not in ("<=", ">=", "="):
        raise ModelCodecError(f"{field} 必须是 <=、>= 或 =")
    return cast(ConstraintSense, sense)


def _decode_constraint(value: object, *, field: str) -> Constraint:
    return Constraint(
        id=_text(_required(value, "id", field=field), field=f"{field}.id"),
        sense=_decode_sense(_required(value, "sense", field=field), field=f"{field}.sense"),
        unit=_text(_optional(value, "unit", ""), field=f"{field}.unit"),
    )


def _direction(value: object, *, field: str) -> Literal["min", "max"]:
    text = _text(value, field=field)
    if text not in ("min", "max"):
        raise ModelCodecError(f"{field} 必须是 min 或 max")
    return cast(Literal["min", "max"], text)


def _encode_vector(value: ArrayLike, *, field: str) -> JsonObject:
    return _encode_array(value, field=field, ndim=1)


def _encode_linear_problem(problem: Problem) -> JsonObject:
    return {
        "kind": "linear_problem",
        "variables": [_encode_variable(variable) for variable in problem.variables],
        "objective": _encode_vector(problem.objective, field="problem.objective"),
        "matrix": _encode_matrix(problem.matrix, field="problem.matrix"),
        "constraints": [_encode_constraint(constraint) for constraint in problem.constraints],
        "rhs": _encode_vector(problem.rhs, field="problem.rhs"),
        "direction": problem.direction,
        "constant": _json_number(problem.constant, field="problem.constant"),
        "objective_unit": problem.objective_unit,
    }


def _decode_linear_problem(value: object) -> Problem:
    variables_value = _required(value, "variables", field="problem")
    constraints_value = _required(value, "constraints", field="problem")
    if not isinstance(variables_value, list):
        raise ModelCodecError("problem.variables 必须是数组")
    if not isinstance(constraints_value, list):
        raise ModelCodecError("problem.constraints 必须是数组")
    return Problem(
        variables=tuple(
            _decode_variable(item, field=f"problem.variables[{index}]")
            for index, item in enumerate(variables_value)
        ),
        objective=_decode_array(
            _required(value, "objective", field="problem"),
            field="problem.objective",
            ndim=1,
        ),
        matrix=_decode_matrix(_required(value, "matrix", field="problem"), field="problem.matrix"),
        constraints=tuple(
            _decode_constraint(item, field=f"problem.constraints[{index}]")
            for index, item in enumerate(constraints_value)
        ),
        rhs=_decode_array(
            _required(value, "rhs", field="problem"),
            field="problem.rhs",
            ndim=1,
        ),
        direction=_direction(
            _required(value, "direction", field="problem"), field="problem.direction"
        ),
        constant=_number(_required(value, "constant", field="problem"), field="problem.constant"),
        objective_unit=_text(
            _required(value, "objective_unit", field="problem"),
            field="problem.objective_unit",
        ),
    )


def _text_tuple(value: object, *, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ModelCodecError(f"{field} 必须是字符串数组")
    return tuple(_text(item, field=f"{field}[{index}]") for index, item in enumerate(value))


def _encode_mip(problem: MixedIntegerProblem) -> JsonObject:
    return {
        "kind": "mixed_integer_problem",
        "linear": _encode_linear_problem(problem.linear),
        "integer_ids": list(problem.integer_ids),
        "binary_ids": list(problem.binary_ids),
    }


def _decode_mip(value: object) -> MixedIntegerProblem:
    return MixedIntegerProblem(
        linear=_decode_linear_problem(_required(value, "linear", field="problem")),
        integer_ids=_text_tuple(
            _required(value, "integer_ids", field="problem"),
            field="problem.integer_ids",
        ),
        binary_ids=_text_tuple(
            _required(value, "binary_ids", field="problem"),
            field="problem.binary_ids",
        ),
    )


def _encode_formula_constraint(constraint: FormulaConstraint) -> JsonObject:
    return {
        "id": constraint.id,
        "formula": constraint.formula,
        "sense": constraint.sense,
        "rhs": _json_number(constraint.rhs, field="constraint.rhs"),
        "unit": constraint.unit,
    }


def _decode_formula_constraint(value: object, *, field: str) -> FormulaConstraint:
    return FormulaConstraint(
        id=_text(_required(value, "id", field=field), field=f"{field}.id"),
        formula=_text(_required(value, "formula", field=field), field=f"{field}.formula"),
        sense=_decode_sense(_required(value, "sense", field=field), field=f"{field}.sense"),
        rhs=_number(_required(value, "rhs", field=field), field=f"{field}.rhs"),
        unit=_text(_optional(value, "unit", ""), field=f"{field}.unit"),
    )


def _encode_nonlinear(problem: NonlinearProblem) -> JsonObject:
    return {
        "kind": "nonlinear_problem",
        "variables": [_encode_variable(variable) for variable in problem.variables],
        "initial": _encode_vector(problem.initial, field="problem.initial"),
        "objective": problem.objective,
        "constraints": [
            _encode_formula_constraint(constraint) for constraint in problem.constraints
        ],
        "direction": problem.direction,
        "objective_unit": problem.objective_unit,
    }


def _decode_nonlinear(value: object) -> NonlinearProblem:
    variables_value = _required(value, "variables", field="problem")
    constraints_value = _required(value, "constraints", field="problem")
    if not isinstance(variables_value, list) or not isinstance(constraints_value, list):
        raise ModelCodecError("problem.variables 和 constraints 必须是数组")
    return NonlinearProblem(
        variables=tuple(
            _decode_variable(item, field=f"problem.variables[{index}]")
            for index, item in enumerate(variables_value)
        ),
        initial=_decode_array(
            _required(value, "initial", field="problem"),
            field="problem.initial",
            ndim=1,
        ),
        objective=_text(_required(value, "objective", field="problem"), field="problem.objective"),
        constraints=tuple(
            _decode_formula_constraint(item, field=f"problem.constraints[{index}]")
            for index, item in enumerate(constraints_value)
        ),
        direction=_direction(
            _required(value, "direction", field="problem"), field="problem.direction"
        ),
        objective_unit=_text(
            _required(value, "objective_unit", field="problem"),
            field="problem.objective_unit",
        ),
    )


def _encode_fit(problem: CurveFitProblem) -> JsonObject:
    return {
        "kind": "curve_fit_problem",
        "x": _encode_vector(problem.x, field="problem.x"),
        "y": _encode_vector(problem.y, field="problem.y"),
        "model": problem.model,
        "degree": problem.degree,
        "formula": problem.formula,
        "parameters": [_encode_variable(variable) for variable in problem.parameters],
        "initial": (
            None
            if problem.initial is None
            else _encode_vector(problem.initial, field="problem.initial")
        ),
        "weights": (
            None
            if problem.weights is None
            else _encode_vector(problem.weights, field="problem.weights")
        ),
    }


def _decode_fit(value: object) -> CurveFitProblem:
    parameters_value = _required(value, "parameters", field="problem")
    if not isinstance(parameters_value, list):
        raise ModelCodecError("problem.parameters 必须是数组")
    model = _text(_required(value, "model", field="problem"), field="problem.model")
    if model not in ("polynomial", "exponential", "custom"):
        raise ModelCodecError("problem.model 不受支持")
    initial_value = _required(value, "initial", field="problem")
    weights_value = _required(value, "weights", field="problem")
    return CurveFitProblem(
        x=_decode_array(_required(value, "x", field="problem"), field="problem.x", ndim=1),
        y=_decode_array(_required(value, "y", field="problem"), field="problem.y", ndim=1),
        model=cast(Literal["polynomial", "exponential", "custom"], model),
        degree=_integer(_required(value, "degree", field="problem"), field="problem.degree"),
        formula=_text(_required(value, "formula", field="problem"), field="problem.formula"),
        parameters=tuple(
            _decode_variable(item, field=f"problem.parameters[{index}]")
            for index, item in enumerate(parameters_value)
        ),
        initial=(
            None
            if initial_value is None
            else _decode_array(initial_value, field="problem.initial", ndim=1)
        ),
        weights=(
            None
            if weights_value is None
            else _decode_array(weights_value, field="problem.weights", ndim=1)
        ),
    )


def encode_model(problem: ModelInput) -> JsonObject:
    """Normalize named CSV models and encode the solver-ready model."""
    if isinstance(problem, DynamicModel):
        return {
            "kind": "dynamic_model",
            "schema_version": MODEL_CODEC_VERSION,
            "model": problem.document(),
        }
    if isinstance(problem, NamedProblem):
        problem = problem.to_linear_problem()
    if isinstance(problem, MixedIntegerProblem):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            **_encode_mip(problem),
        }
    if isinstance(problem, NonlinearProblem):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            **_encode_nonlinear(problem),
        }
    if isinstance(problem, CurveFitProblem):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            **_encode_fit(problem),
        }
    if isinstance(problem, Problem):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            **_encode_linear_problem(problem),
        }
    raise TypeError(f"不支持的模型类型: {type(problem).__name__}")


def decode_model(payload: object) -> Model:
    """Reconstruct a supported numerical model."""
    version = _integer(
        _required(payload, "schema_version", field="problem"),
        field="problem.schema_version",
    )
    if version != MODEL_CODEC_VERSION:
        raise ModelCodecError(f"不支持的模型版本: {version}")
    kind = _text(_required(payload, "kind", field="problem"), field="problem.kind")
    if kind == "dynamic_model":
        try:
            return DynamicModel.parse(_required(payload, "model", field="problem"))
        except (ValueError, OverflowError) as error:
            raise ModelCodecError(str(error)) from error
    if kind == "linear_problem":
        return _decode_linear_problem(payload)
    if kind == "mixed_integer_problem":
        return _decode_mip(payload)
    if kind == "nonlinear_problem":
        return _decode_nonlinear(payload)
    if kind == "curve_fit_problem":
        return _decode_fit(payload)
    raise ModelCodecError(f"不支持的模型类型: {kind}")


def encode_options(options: AnyOptions | None) -> JsonObject | None:
    """Encode solver options while preserving the nonlinear-specific fields."""
    if options is None:
        return None
    if isinstance(options, NonlinearOptions):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            "kind": "nonlinear_options",
            "time_limit_seconds": options.time_limit_seconds,
            "max_iterations": options.max_iterations,
            "ftol": options.ftol,
        }
    if isinstance(options, SolveOptions):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            "kind": "solve_options",
            "time_limit_seconds": options.time_limit_seconds,
        }
    raise TypeError(f"不支持的选项类型: {type(options).__name__}")


def decode_options(payload: object | None) -> AnyOptions | None:
    """Safely reconstruct solver options."""
    if payload is None:
        return None
    version = _integer(
        _required(payload, "schema_version", field="options"),
        field="options.schema_version",
    )
    if version != MODEL_CODEC_VERSION:
        raise ModelCodecError(f"不支持的选项版本: {version}")
    kind = _text(_required(payload, "kind", field="options"), field="options.kind")
    time_limit = _number(
        _required(payload, "time_limit_seconds", field="options"),
        field="options.time_limit_seconds",
    )
    if kind == "solve_options":
        return SolveOptions(time_limit_seconds=time_limit)
    if kind == "nonlinear_options":
        return NonlinearOptions(
            time_limit_seconds=time_limit,
            max_iterations=_integer(
                _required(payload, "max_iterations", field="options"),
                field="options.max_iterations",
            ),
            ftol=_number(_required(payload, "ftol", field="options"), field="options.ftol"),
        )
    raise ModelCodecError(f"不支持的选项类型: {kind}")


def _encode_issue(issue: Issue) -> JsonObject:
    return {
        "code": issue.code,
        "field": issue.field,
        "message": issue.message,
        "row": issue.row,
        "column": issue.column,
        "entity_id": issue.entity_id,
    }


def _decode_issue(value: object, *, field: str) -> Issue:
    return Issue(
        code=_text(_required(value, "code", field=field), field=f"{field}.code"),
        field=_text(_required(value, "field", field=field), field=f"{field}.field"),
        message=_text(_required(value, "message", field=field), field=f"{field}.message"),
        row=_optional_integer(_required(value, "row", field=field), field=f"{field}.row"),
        column=_optional_integer(_required(value, "column", field=field), field=f"{field}.column"),
        entity_id=_optional_text(
            _required(value, "entity_id", field=field), field=f"{field}.entity_id"
        ),
    )


def _encode_diagnostic(diagnostic: Diagnostic) -> JsonObject:
    return {
        "entity_id": diagnostic.entity_id,
        "kind": diagnostic.kind,
        "unit": diagnostic.unit,
        "actual": diagnostic.actual,
        "limit": diagnostic.limit,
        "slack": diagnostic.slack,
        "residual": diagnostic.residual,
        "violation": diagnostic.violation,
        "tolerance": diagnostic.tolerance,
    }


def _decode_diagnostic(value: object, *, field: str) -> Diagnostic:
    kind = _text(_required(value, "kind", field=field), field=f"{field}.kind")
    if kind not in ("constraint", "lower_bound", "upper_bound"):
        raise ModelCodecError(f"{field}.kind 不受支持")
    return Diagnostic(
        entity_id=_text(_required(value, "entity_id", field=field), field=f"{field}.entity_id"),
        kind=cast(Literal["constraint", "lower_bound", "upper_bound"], kind),
        unit=_text(_required(value, "unit", field=field), field=f"{field}.unit"),
        actual=_number(_required(value, "actual", field=field), field=f"{field}.actual"),
        limit=_number(_required(value, "limit", field=field), field=f"{field}.limit"),
        slack=_optional_number(_required(value, "slack", field=field), field=f"{field}.slack"),
        residual=_optional_number(
            _required(value, "residual", field=field), field=f"{field}.residual"
        ),
        violation=_number(_required(value, "violation", field=field), field=f"{field}.violation"),
        tolerance=_number(_required(value, "tolerance", field=field), field=f"{field}.tolerance"),
    )


def _encode_metrics(metrics: Metrics) -> JsonObject:
    return {
        "compile_seconds": metrics.compile_seconds,
        "solve_seconds": metrics.solve_seconds,
        "verify_seconds": metrics.verify_seconds,
        "iterations": metrics.iterations,
        "backend_version": metrics.backend_version,
        "method": metrics.method,
        "raw_status": metrics.raw_status,
        "raw_message": metrics.raw_message,
    }


def _decode_metrics(value: object, *, field: str) -> Metrics:
    return Metrics(
        compile_seconds=_number(
            _required(value, "compile_seconds", field=field),
            field=f"{field}.compile_seconds",
        ),
        solve_seconds=_number(
            _required(value, "solve_seconds", field=field),
            field=f"{field}.solve_seconds",
        ),
        verify_seconds=_number(
            _required(value, "verify_seconds", field=field),
            field=f"{field}.verify_seconds",
        ),
        iterations=_optional_integer(
            _required(value, "iterations", field=field), field=f"{field}.iterations"
        ),
        backend_version=_optional_text(
            _required(value, "backend_version", field=field),
            field=f"{field}.backend_version",
        ),
        method=_text(_required(value, "method", field=field), field=f"{field}.method"),
        raw_status=_optional_integer(
            _required(value, "raw_status", field=field), field=f"{field}.raw_status"
        ),
        raw_message=_optional_text(
            _required(value, "raw_message", field=field), field=f"{field}.raw_message"
        ),
    )


def _status_text(status: SolveStatus | str) -> str:
    return status.value if isinstance(status, SolveStatus) else str(status)


def _encode_values(values: dict[str, float]) -> JsonObject:
    return {name: _json_number(value, field=f"values.{name}") for name, value in values.items()}


def _decode_values(value: object, *, field: str) -> dict[str, float]:
    if not isinstance(value, dict):
        raise ModelCodecError(f"{field} 必须是对象")
    result: dict[str, float] = {}
    for name, item in value.items():
        if not isinstance(name, str):
            raise ModelCodecError(f"{field} 的键必须是字符串")
        result[name] = _number(item, field=f"{field}.{name}")
    return result


def _encode_linear_solution(solution: Solution) -> JsonObject:
    return {
        "solve_status": _status_text(solution.solve_status),
        "metrics": _encode_metrics(solution.metrics),
        "values": _encode_values(solution.values),
        "objective": solution.objective,
        "objective_unit": solution.objective_unit,
        "diagnostics": [_encode_diagnostic(diagnostic) for diagnostic in solution.diagnostics],
        "issues": [_encode_issue(issue) for issue in solution.issues],
        "max_violation": solution.max_violation,
    }


def _linear_solution_fields(
    value: object,
) -> tuple[
    SolveStatus,
    Metrics,
    dict[str, float],
    float | None,
    str,
    tuple[Diagnostic, ...],
    tuple[Issue, ...],
    float | None,
]:
    status_text = _text(
        _required(value, "solve_status", field="solution"), field="solution.solve_status"
    )
    try:
        status = SolveStatus(status_text)
    except ValueError as error:
        raise ModelCodecError(f"solution.solve_status 不受支持: {status_text}") from error
    diagnostics = _required(value, "diagnostics", field="solution")
    issues = _required(value, "issues", field="solution")
    if not isinstance(diagnostics, list) or not isinstance(issues, list):
        raise ModelCodecError("solution.diagnostics 和 issues 必须是数组")
    return (
        status,
        _decode_metrics(
            _required(value, "metrics", field="solution"),
            field="solution.metrics",
        ),
        _decode_values(
            _required(value, "values", field="solution"),
            field="solution.values",
        ),
        _optional_number(
            _required(value, "objective", field="solution"), field="solution.objective"
        ),
        _text(
            _required(value, "objective_unit", field="solution"),
            field="solution.objective_unit",
        ),
        tuple(
            _decode_diagnostic(item, field=f"solution.diagnostics[{index}]")
            for index, item in enumerate(diagnostics)
        ),
        tuple(
            _decode_issue(item, field=f"solution.issues[{index}]")
            for index, item in enumerate(issues)
        ),
        _optional_number(
            _required(value, "max_violation", field="solution"),
            field="solution.max_violation",
        ),
    )


def _decode_linear_solution(value: object) -> Solution:
    (
        status,
        metrics,
        values,
        objective,
        objective_unit,
        diagnostics,
        issues,
        max_violation,
    ) = _linear_solution_fields(value)
    return Solution(
        status,
        metrics,
        values,
        objective,
        objective_unit,
        diagnostics,
        issues,
        max_violation,
    )


def _encode_mip_solution(solution: MixedIntegerSolution) -> JsonObject:
    incumbent: JsonObject | None = (
        None
        if solution.incumbent is None
        else {
            "values": _encode_values(solution.incumbent.values),
            "objective": solution.incumbent.objective,
        }
    )
    return {
        **_encode_linear_solution(solution),
        "incumbent": incumbent,
        "dual_bound": solution.dual_bound,
        "absolute_gap": solution.absolute_gap,
        "mip_gap": solution.mip_gap,
        "node_count": solution.node_count,
    }


def _decode_mip_solution(value: object) -> MixedIntegerSolution:
    fields = _linear_solution_fields(value)
    incumbent_value = _required(value, "incumbent", field="solution")
    incumbent = None
    if incumbent_value is not None:
        incumbent = Incumbent(
            values=_decode_values(
                _required(incumbent_value, "values", field="solution.incumbent"),
                field="solution.incumbent.values",
            ),
            objective=_number(
                _required(incumbent_value, "objective", field="solution.incumbent"),
                field="solution.incumbent.objective",
            ),
        )
    return MixedIntegerSolution(
        fields[0],
        fields[1],
        fields[2],
        fields[3],
        fields[4],
        fields[5],
        fields[6],
        fields[7],
        incumbent=incumbent,
        dual_bound=_optional_number(
            _required(value, "dual_bound", field="solution"),
            field="solution.dual_bound",
        ),
        absolute_gap=_optional_number(
            _required(value, "absolute_gap", field="solution"),
            field="solution.absolute_gap",
        ),
        mip_gap=_optional_number(
            _required(value, "mip_gap", field="solution"), field="solution.mip_gap"
        ),
        node_count=_optional_integer(
            _required(value, "node_count", field="solution"),
            field="solution.node_count",
        ),
    )


def _encode_nonlinear_solution(solution: NonlinearSolution) -> JsonObject:
    return {
        "solve_status": solution.solve_status,
        "metrics": _encode_metrics(solution.metrics),
        "values": _encode_values(solution.values),
        "objective": solution.objective,
        "objective_unit": solution.objective_unit,
        "diagnostics": [_encode_diagnostic(diagnostic) for diagnostic in solution.diagnostics],
        "stationarity_error": solution.stationarity_error,
        "issues": [_encode_issue(issue) for issue in solution.issues],
    }


def _decode_nonlinear_solution(value: object) -> NonlinearSolution:
    diagnostics = _required(value, "diagnostics", field="solution")
    issues = _required(value, "issues", field="solution")
    if not isinstance(diagnostics, list) or not isinstance(issues, list):
        raise ModelCodecError("solution.diagnostics 和 issues 必须是数组")
    return NonlinearSolution(
        solve_status=_text(
            _required(value, "solve_status", field="solution"),
            field="solution.solve_status",
        ),
        metrics=_decode_metrics(
            _required(value, "metrics", field="solution"), field="solution.metrics"
        ),
        values=_decode_values(
            _required(value, "values", field="solution"), field="solution.values"
        ),
        objective=_optional_number(
            _required(value, "objective", field="solution"), field="solution.objective"
        ),
        objective_unit=_text(
            _required(value, "objective_unit", field="solution"),
            field="solution.objective_unit",
        ),
        diagnostics=tuple(
            _decode_diagnostic(item, field=f"solution.diagnostics[{index}]")
            for index, item in enumerate(diagnostics)
        ),
        stationarity_error=_optional_number(
            _required(value, "stationarity_error", field="solution"),
            field="solution.stationarity_error",
        ),
        issues=tuple(
            _decode_issue(item, field=f"solution.issues[{index}]")
            for index, item in enumerate(issues)
        ),
    )


def _encode_indices(values: tuple[int, ...]) -> list[JsonValue]:
    return [int(value) for value in values]


def _decode_indices(value: object, *, field: str) -> NDArray[np.int64]:
    if not isinstance(value, list):
        raise ModelCodecError(f"{field} 必须是整数数组")
    indices = [_integer(item, field=f"{field}[{index}]") for index, item in enumerate(value)]
    try:
        return np.asarray(indices, dtype=np.int64)
    except OverflowError as error:
        raise ModelCodecError(f"{field} 超出平台整数范围") from error


def _encode_fit_solution(solution: FitSolution) -> JsonObject:
    return {
        "solve_status": solution.solve_status,
        "metrics": _encode_metrics(solution.metrics),
        "parameters": _encode_values(solution.parameters),
        "predictions": (
            None
            if solution.predictions is None
            else _encode_vector(solution.predictions, field="solution.predictions")
        ),
        "residuals": (
            None
            if solution.residuals is None
            else _encode_vector(solution.residuals, field="solution.residuals")
        ),
        "rss": solution.rss,
        "weighted_rss": solution.weighted_rss,
        "rank": solution.rank,
        "dof": solution.dof,
        "sample_indices": _encode_indices(solution.sample_indices),
        "warnings": list(solution.warnings),
        "issues": [_encode_issue(issue) for issue in solution.issues],
    }


def _decode_fit_solution(value: object) -> FitSolution:
    issues = _required(value, "issues", field="solution")
    warnings = _required(value, "warnings", field="solution")
    if not isinstance(issues, list) or not isinstance(warnings, list):
        raise ModelCodecError("solution.issues 和 warnings 必须是数组")
    predictions = _required(value, "predictions", field="solution")
    residuals = _required(value, "residuals", field="solution")
    return FitSolution(
        solve_status=_text(
            _required(value, "solve_status", field="solution"),
            field="solution.solve_status",
        ),
        metrics=_decode_metrics(
            _required(value, "metrics", field="solution"), field="solution.metrics"
        ),
        parameters=_decode_values(
            _required(value, "parameters", field="solution"),
            field="solution.parameters",
        ),
        predictions=(
            None
            if predictions is None
            else _decode_array(predictions, field="solution.predictions", ndim=1)
        ),
        residuals=(
            None
            if residuals is None
            else _decode_array(residuals, field="solution.residuals", ndim=1)
        ),
        rss=_optional_number(_required(value, "rss", field="solution"), field="solution.rss"),
        weighted_rss=_optional_number(
            _required(value, "weighted_rss", field="solution"),
            field="solution.weighted_rss",
        ),
        rank=_optional_integer(_required(value, "rank", field="solution"), field="solution.rank"),
        dof=_optional_integer(_required(value, "dof", field="solution"), field="solution.dof"),
        sample_indices=tuple(
            int(item)
            for item in _decode_indices(
                _required(value, "sample_indices", field="solution"),
                field="solution.sample_indices",
            ).tolist()
        ),
        warnings=tuple(
            _text(item, field=f"solution.warnings[{index}]") for index, item in enumerate(warnings)
        ),
        issues=tuple(
            _decode_issue(item, field=f"solution.issues[{index}]")
            for index, item in enumerate(issues)
        ),
    )


def encode_solution(solution: AnySolution) -> JsonObject:
    """Encode one supported solver result."""
    if isinstance(solution, TimeResponse):
        return {
            "kind": "time_response",
            "schema_version": MODEL_CODEC_VERSION,
            "response": solution.document(),
        }
    if isinstance(solution, MixedIntegerSolution):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            "kind": "mixed_integer_solution",
            **_encode_mip_solution(solution),
        }
    if isinstance(solution, NonlinearSolution):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            "kind": "nonlinear_solution",
            **_encode_nonlinear_solution(solution),
        }
    if isinstance(solution, FitSolution):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            "kind": "fit_solution",
            **_encode_fit_solution(solution),
        }
    if isinstance(solution, Solution):
        return {
            "schema_version": MODEL_CODEC_VERSION,
            "kind": "linear_solution",
            **_encode_linear_solution(solution),
        }
    raise TypeError(f"不支持的结果类型: {type(solution).__name__}")


def decode_solution(payload: object) -> AnySolution:
    """Reconstruct one supported solver result."""
    version = _integer(
        _required(payload, "schema_version", field="solution"),
        field="solution.schema_version",
    )
    if version != MODEL_CODEC_VERSION:
        raise ModelCodecError(f"不支持的结果版本: {version}")
    kind = _text(_required(payload, "kind", field="solution"), field="solution.kind")
    if kind == "time_response":
        try:
            return TimeResponse.parse(_required(payload, "response", field="solution"))
        except (ValueError, OverflowError) as error:
            raise ModelCodecError(str(error)) from error
    if kind == "linear_solution":
        return _decode_linear_solution(payload)
    if kind == "mixed_integer_solution":
        return _decode_mip_solution(payload)
    if kind == "nonlinear_solution":
        return _decode_nonlinear_solution(payload)
    if kind == "fit_solution":
        return _decode_fit_solution(payload)
    raise ModelCodecError(f"不支持的结果类型: {kind}")
