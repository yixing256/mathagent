"""Adapters for the visual and specialist editors."""

import json
from typing import cast

from mathagent.core.contracts import JsonObject
from mathagent.core.dynamic_types import DynamicModel
from mathagent.core.lp_types import Constraint, Problem, Variable
from mathagent.services.solve_service import SolveRequest


def fields_source(values: dict[str, object]) -> str:
    return (
        "\n".join(
            f"{k} = {json.dumps(v, ensure_ascii=False,allow_nan=False)}" for k, v in values.items()
        )
        + "\n"
    )


def dynamic_source(model: DynamicModel) -> str:
    return fields_source({"kind": "dynamic", **model.document()})


def linear_source(req: SolveRequest) -> str:
    fields: dict[str, object] = {
        "kind": "linear",
        "direction": req.direction,
        "names": [x.id for x in req.variables],
        "objective": req.objective,
        "constant": req.constant,
        "matrix": req.matrix,
        "sense": [c.sense for c in req.constraints],
        "rhs": req.rhs,
    }
    for key in ("lower", "upper"):
        values = [getattr(x, key) for x in req.variables]
        if any(v is not None for v in values):
            fields[key] = ["" if v is None else v for v in values]
    return fields_source(fields)


def linear_request(problem: Problem, extra: JsonObject) -> SolveRequest:
    ids = extra.get("constraints")
    units = extra.get("units")
    return SolveRequest(
        tuple(
            Variable(
                v.id,
                str(units[i]) if isinstance(units, list) and i < len(units) else v.unit,
                v.lower,
                v.upper,
            )
            for i, v in enumerate(problem.variables)
        ),
        cast(tuple[float, ...], problem.objective),
        cast(tuple[tuple[float, ...], ...], problem.matrix),
        tuple(
            Constraint(
                str(ids[i]) if isinstance(ids, list) and i < len(ids) else c.id, c.sense, c.unit
            )
            for i, c in enumerate(problem.constraints)
        ),
        cast(tuple[float, ...], problem.rhs),
        problem.direction,
        problem.constant,
        str(extra.get("objective_unit", problem.objective_unit)),
    )
