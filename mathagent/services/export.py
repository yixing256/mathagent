"""Export one persisted run without losing precision or nullable values."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Final, Literal

from mathagent.core.contracts import JsonObject, RunRecord
from mathagent.core.dynamic_types import TimeResponse
from mathagent.core.fit_types import FitSolution
from mathagent.core.lp_types import Diagnostic, Issue, Metrics, Solution
from mathagent.core.mip_types import MixedIntegerSolution
from mathagent.core.nonlinear_types import NonlinearSolution
from mathagent.services._jsonio import atomic_write_json, atomic_write_text, dumps
from mathagent.services.model_codec import AnySolution, decode_solution
from mathagent.services.project_store import (
    MANIFEST_FILENAME,
    PROJECT_LOCK_FILENAME,
    RUNS_DIRECTORY,
    ProjectStore,
    run_record_to_payload,
)

ExportFormat = Literal["json", "csv"]
CSV_HEADERS: Final[tuple[str, ...]] = ("section", "item", "value", "unit", "detail")


class ExportError(ValueError):
    """Raised when an export target or run cannot be exported."""


def _number_text(value: float | int | None) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _detail(values: JsonObject) -> str:
    return dumps(values, indent=None)


def _metrics_rows(metrics: Metrics) -> list[tuple[str, str, str, str, str]]:
    values: tuple[tuple[str, float | int | str | None], ...] = (
        ("compile_seconds", metrics.compile_seconds),
        ("solve_seconds", metrics.solve_seconds),
        ("verify_seconds", metrics.verify_seconds),
        ("iterations", metrics.iterations),
        ("backend_version", metrics.backend_version),
        ("method", metrics.method),
        ("raw_status", metrics.raw_status),
        ("raw_message", metrics.raw_message),
    )
    rows: list[tuple[str, str, str, str, str]] = []
    for key, value in values:
        if isinstance(value, float):
            text = _number_text(value)
        else:
            text = "" if value is None else str(value)
        rows.append(("metric", key, text, "", ""))
    return rows


def _diagnostic_rows(
    diagnostics: tuple[Diagnostic, ...],
) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = []
    for index, diagnostic in enumerate(diagnostics):
        rows.append(
            (
                "diagnostic",
                str(index),
                _number_text(diagnostic.actual),
                diagnostic.unit,
                _detail(
                    {
                        "entity_id": diagnostic.entity_id,
                        "kind": diagnostic.kind,
                        "limit": diagnostic.limit,
                        "slack": diagnostic.slack,
                        "residual": diagnostic.residual,
                        "violation": diagnostic.violation,
                        "tolerance": diagnostic.tolerance,
                    }
                ),
            )
        )
    return rows


def _issue_rows(
    issues: tuple[Issue, ...],
) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = []
    for index, issue in enumerate(issues):
        rows.append(
            (
                "issue",
                str(index),
                issue.code,
                "",
                _detail(
                    {
                        "field": issue.field,
                        "message": issue.message,
                        "row": issue.row,
                        "column": issue.column,
                        "entity_id": issue.entity_id,
                    }
                ),
            )
        )
    return rows


def _problem_variables(record: RunRecord) -> tuple[tuple[str, str], ...]:
    problem = record.problem
    if problem.get("kind") == "mixed_integer_problem":
        linear = problem.get("linear")
        if isinstance(linear, dict):
            problem = linear
    variables = problem.get("variables")
    if not isinstance(variables, list):
        return ()
    result: list[tuple[str, str]] = []
    for item in variables:
        if not isinstance(item, dict):
            continue
        identifier = item.get("id")
        unit = item.get("unit")
        if isinstance(identifier, str):
            result.append((identifier, unit if isinstance(unit, str) else ""))
    return tuple(result)


def _value_rows(
    *,
    section: str,
    values: dict[str, float],
    variables: tuple[tuple[str, str], ...],
) -> list[tuple[str, str, str, str, str]]:
    units = dict(variables)
    ordered_ids = [identifier for identifier, _unit in variables]
    ordered_ids.extend(identifier for identifier in values if identifier not in units)
    return [
        (
            section,
            identifier,
            _number_text(values.get(identifier)),
            units.get(identifier, ""),
            "",
        )
        for identifier in ordered_ids
    ]


def _base_solution_rows(
    record: RunRecord,
    solution: Solution,
) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = [
        ("solution", "solve_status", str(solution.solve_status), "", ""),
        (
            "solution",
            "objective",
            _number_text(solution.objective),
            solution.objective_unit,
            "",
        ),
    ]
    rows.extend(
        _value_rows(
            section="variable",
            values=solution.values,
            variables=_problem_variables(record),
        )
    )
    rows.extend(_metrics_rows(solution.metrics))
    rows.extend(_diagnostic_rows(solution.diagnostics))
    rows.extend(_issue_rows(solution.issues))
    return rows


def _mip_rows(
    record: RunRecord,
    solution: MixedIntegerSolution,
) -> list[tuple[str, str, str, str, str]]:
    rows = _base_solution_rows(record, solution)
    incumbent = solution.incumbent
    if incumbent is not None:
        rows.append(
            (
                "incumbent",
                "objective",
                _number_text(incumbent.objective),
                solution.objective_unit,
                "",
            )
        )
        rows.extend(
            _value_rows(
                section="incumbent",
                values=incumbent.values,
                variables=_problem_variables(record),
            )
        )
    rows.extend(
        (
            ("mixed_integer", "dual_bound", _number_text(solution.dual_bound), "", ""),
            (
                "mixed_integer",
                "absolute_gap",
                _number_text(solution.absolute_gap),
                "",
                "",
            ),
            ("mixed_integer", "mip_gap", _number_text(solution.mip_gap), "", ""),
            (
                "mixed_integer",
                "node_count",
                _number_text(solution.node_count),
                "",
                "",
            ),
        )
    )
    return rows


def _nonlinear_rows(
    record: RunRecord,
    solution: NonlinearSolution,
) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = [
        ("solution", "solve_status", solution.solve_status, "", ""),
        (
            "solution",
            "objective",
            _number_text(solution.objective),
            solution.objective_unit,
            "",
        ),
    ]
    rows.extend(
        _value_rows(
            section="variable",
            values=solution.values,
            variables=_problem_variables(record),
        )
    )
    rows.extend(_metrics_rows(solution.metrics))
    rows.extend(_diagnostic_rows(solution.diagnostics))
    rows.extend(_issue_rows(solution.issues))
    rows.append(
        (
            "nonlinear",
            "stationarity_error",
            _number_text(solution.stationarity_error),
            "",
            "",
        )
    )
    return rows


def _fit_rows(
    record: RunRecord,
    solution: FitSolution,
) -> list[tuple[str, str, str, str, str]]:
    units = dict(_problem_variables(record))
    rows: list[tuple[str, str, str, str, str]] = [
        ("solution", "solve_status", solution.solve_status, "", ""),
        ("fit", "rss", _number_text(solution.rss), "", ""),
        ("fit", "weighted_rss", _number_text(solution.weighted_rss), "", ""),
        ("fit", "rank", _number_text(solution.rank), "", ""),
        ("fit", "dof", _number_text(solution.dof), "", ""),
    ]
    rows.extend(
        ("parameter", name, _number_text(value), units.get(name, ""), "")
        for name, value in solution.parameters.items()
    )
    rows.extend(_metrics_rows(solution.metrics))
    predictions = None if solution.predictions is None else solution.predictions.tolist()
    residuals = None if solution.residuals is None else solution.residuals.tolist()
    # Predictions and residuals cover every original row, including rows
    # with zero weight. sample_indices describes only the rows used to fit.
    sample_count = max(len(predictions or ()), len(residuals or ()))
    for position in range(sample_count):
        prediction = (
            predictions[position]
            if predictions is not None and position < len(predictions)
            else None
        )
        residual = (
            residuals[position] if residuals is not None and position < len(residuals) else None
        )
        rows.append(
            (
                "fit_sample",
                str(position),
                _number_text(prediction),
                "",
                _detail({"residual": residual}),
            )
        )
    rows.extend(
        ("warning", str(index), text, "", "") for index, text in enumerate(solution.warnings)
    )
    rows.extend(_issue_rows(solution.issues))
    return rows


def _csv_rows(
    record: RunRecord, solution: AnySolution | None
) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = [
        ("run", "run_id", record.run_id, "", ""),
        ("run", "task_id", record.task_id, "", ""),
        ("run", "status", record.status, "", ""),
        ("run", "created_at", record.created_at, "", ""),
    ]
    if solution is None:
        rows.append(("run", "error", record.error or "", "", ""))
        return rows
    if isinstance(solution, MixedIntegerSolution):
        rows.extend(_mip_rows(record, solution))
    elif isinstance(solution, NonlinearSolution):
        rows.extend(_nonlinear_rows(record, solution))
    elif isinstance(solution, FitSolution):
        rows.extend(_fit_rows(record, solution))
    elif isinstance(solution, Solution):
        rows.extend(_base_solution_rows(record, solution))
    else:  # pragma: no cover - decode_solution already enforces this union.
        raise ExportError(f"不支持导出结果类型: {type(solution).__name__}")
    return rows


def export_target(store: ProjectStore, destination: str | Path) -> Path:
    """Validate a report destination against the project's internal files."""
    target = Path(destination)
    resolved = target.resolve()
    protected_files = (
        store.directory,
        store.directory / MANIFEST_FILENAME,
        store.directory / PROJECT_LOCK_FILENAME,
    )
    if any(resolved == path.resolve() for path in protected_files) or resolved.is_relative_to(
        (store.directory / RUNS_DIRECTORY).resolve()
    ):
        raise ExportError("导出位置是工程内部记录，请选择其他文件")
    return target


def export_run_json(
    store: ProjectStore,
    run_id: str,
    destination: str | Path,
) -> Path:
    """Export the complete versioned record for exactly one run."""
    record = store.load_run(run_id)
    target = export_target(store, destination)
    atomic_write_json(target, run_record_to_payload(record))
    return target


def export_run_csv(
    store: ProjectStore,
    run_id: str,
    destination: str | Path,
) -> Path:
    """Export a stable, UTF-8 CSV for exactly one run."""
    record = store.load_run(run_id)
    target = export_target(store, destination)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    solution = decode_solution(record.solution) if record.solution is not None else None
    if isinstance(solution, TimeResponse):
        revision_id = (record.input_snapshot or {}).get("revision_id", "")
        writer.writerow(("run_id", "revision_id", "time_s", "target", "output", "control"))
        for tick, output, control in zip(
            solution.time, solution.output, solution.control, strict=True
        ):
            writer.writerow((run_id, revision_id, tick, solution.target, output, control))
    else:
        writer.writerow(CSV_HEADERS)
        writer.writerows(_csv_rows(record, solution))
    atomic_write_text(target, buffer.getvalue(), encoding="utf-8-sig")
    return target


def export_run(
    store: ProjectStore,
    run_id: str,
    destination: str | Path,
    *,
    file_format: ExportFormat | None = None,
) -> Path:
    """Dispatch to JSON or CSV export, defaulting from the file extension."""
    target = Path(destination)
    chosen = file_format or target.suffix.lower().removeprefix(".")
    if chosen == "json":
        return export_run_json(store, run_id, target)
    if chosen == "csv":
        return export_run_csv(store, run_id, target)
    raise ExportError("导出格式必须是 json 或 csv")
