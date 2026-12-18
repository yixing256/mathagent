"""Adapters for the visual and specialist editors."""

import json
import re
import tomllib
from dataclasses import replace
from typing import cast

from mathagent.core.contracts import JsonObject
from mathagent.core.dynamic_types import DynamicModel
from mathagent.core.lp_types import Constraint, Problem, Variable
from mathagent.services.solve_service import SolveRequest


def undo_source(before: str, applied: str, current: str) -> str | None:
    """Revert a trial while preserving unrelated edits, including TOML comments."""
    if current == applied:
        return before
    if before == applied:
        return current
    try:
        old, new, now = (tomllib.loads(s) for s in (before, applied, current))
        if old.keys() != new.keys() or now.get("kind") != new.get("kind"):
            return None
        changed = {key for key in old if old[key] != new[key]}
        expected = dict(now)
        for key in changed:
            if now.get(key) != new[key] or isinstance(old[key], dict):
                return None
            expected[key] = old[key]
            pattern = rf"(?m)^(\s*{re.escape(key)}\s*=\s*)[^#\n]+"
            value = json.dumps(old[key], ensure_ascii=False, allow_nan=False)
            replacement = r"\g<1>" + value.replace("\\", "\\\\")
            current, count = re.subn(pattern, replacement, current)
            if count != 1:
                return None
        return current if tomllib.loads(current) == expected else None
    except (TypeError, ValueError):
        return None


def fields_source(values: dict[str, object]) -> str:
    return (
        "\n".join(
            f"{k} = {json.dumps(v, ensure_ascii=False,allow_nan=False)}" for k, v in values.items()
        )
        + "\n"
    )


def dynamic_source(model: DynamicModel) -> str:
    return fields_source({"kind": "dynamic", **model.document()})


def resize_linear(columns: int, rows: int, original: SolveRequest | None = None) -> SolveRequest:
    """Keep the top-left rectangle. Never reuse a user-defined name on expansion."""
    if not 1 <= columns <= 1000 or not 1 <= rows <= 1000:
        raise ValueError("变量和约束各需 1 至 1000 项。")
    base = original or SolveRequest((), (), (), (), (), objective_unit="")
    variables = list(base.variables[:columns])
    constraints = list(base.constraints[:rows])

    def names(prefix: str, used: set[str], total: int) -> list[str]:
        result: list[str] = []
        index = len(used) + 1
        while len(used) + len(result) < total:
            name = f"{prefix}{index}"
            if name not in used:
                result.append(name)
            index += 1
        return result

    variables.extend(Variable(name) for name in names("x", {v.id for v in variables}, columns))
    constraints.extend(
        Constraint(name, "<=") for name in names("c", {c.id for c in constraints}, rows)
    )

    def fit(values: tuple[float, ...], size: int) -> tuple[float, ...]:
        return values[:size] + (0.0,) * max(0, size - len(values))

    matrix = tuple(fit(row, columns) for row in base.matrix[:rows])
    return replace(
        base,
        variables=tuple(variables),
        constraints=tuple(constraints),
        objective=fit(base.objective, columns),
        matrix=matrix + ((0.0,) * columns,) * (rows - len(matrix)),
        rhs=fit(base.rhs, rows),
    )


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
    constraint_units = extra.get("constraint_units")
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
                str(ids[i]) if isinstance(ids, list) and i < len(ids) else c.id,
                c.sense,
                str(constraint_units[i])
                if isinstance(constraint_units, list) and i < len(constraint_units)
                else c.unit,
            )
            for i, c in enumerate(problem.constraints)
        ),
        cast(tuple[float, ...], problem.rhs),
        problem.direction,
        problem.constant,
        str(extra.get("objective_unit", problem.objective_unit)),
    )
