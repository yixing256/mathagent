"""Tests for run-bound, full-precision JSON and CSV exports."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import numpy as np
import pytest
from mathagent.core.fit_types import CurveFitProblem, FitSolution
from mathagent.core.lp_types import Metrics, Solution, SolveStatus
from mathagent.core.mip_types import Incumbent, MixedIntegerProblem, MixedIntegerSolution
from mathagent.core.nonlinear_types import (
    FormulaConstraint,
    NonlinearProblem,
    NonlinearSolution,
)
from mathagent.services._jsonio import loads, read_json_object
from mathagent.services.export import ExportError, export_run, export_run_csv, export_run_json
from mathagent.services.project_store import MANIFEST_FILENAME, PROJECT_LOCK_FILENAME, ProjectStore

from .helpers import profit_case


def _csv_rows(path: Path) -> list[dict[str, str]]:
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    text = path.read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def test_export_uses_selected_run_not_current_run(tmp_path: Path) -> None:
    first = profit_case(100_000.0)
    second = profit_case(80_000.0)
    store = ProjectStore.create(tmp_path / "工程", "历史导出")
    store.save_run(
        first.problem,
        first.solution,
        task_id="task-first",
        run_id="run-first",
        input_snapshot={"note": "第一次"},
    )
    store.save_run(
        second.problem,
        second.solution,
        task_id="task-second",
        run_id="run-second",
    )
    store.set_current_run("run-second")

    csv_path = tmp_path / "第一次结果.csv"
    json_path = tmp_path / "第一次结果.json"
    export_run_csv(store, "run-first", csv_path)
    export_run_json(store, "run-first", json_path)

    rows = _csv_rows(csv_path)
    assert {
        "section": "solution",
        "item": "objective",
        "value": "100000.0",
        "unit": "万元",
        "detail": "",
    } in rows
    assert all(row["value"] != "80000.0" for row in rows)
    assert store.load_run("run-first").input_snapshot == {"note": "第一次"}
    json_payload = read_json_object(json_path)
    assert json_payload["run_id"] == "run-first"
    assert json_payload["input_snapshot"] == {"note": "第一次"}


def test_empty_objective_stays_empty_while_zero_stays_zero(tmp_path: Path) -> None:
    case = profit_case()
    store = ProjectStore.create(tmp_path / "工程", "空目标")
    infeasible = Solution(
        SolveStatus.INFEASIBLE,
        Metrics(iterations=0),
        objective=None,
        objective_unit="万元",
    )
    store.save_run(
        case.problem,
        infeasible,
        task_id="task-empty",
        run_id="run-empty",
    )
    empty_csv = tmp_path / "empty.csv"
    export_run_csv(store, "run-empty", empty_csv)
    empty_rows = _csv_rows(empty_csv)
    empty_objective = next(
        row for row in empty_rows if row["section"] == "solution" and row["item"] == "objective"
    )
    assert empty_objective["value"] == ""

    zero_case = profit_case(0.0)
    store.save_run(
        zero_case.problem,
        zero_case.solution,
        task_id="task-zero",
        run_id="run-zero",
    )
    zero_csv = tmp_path / "zero.csv"
    export_run_csv(store, "run-zero", zero_csv)
    zero_row = next(
        row
        for row in _csv_rows(zero_csv)
        if row["section"] == "solution" and row["item"] == "objective"
    )
    assert zero_row["value"] == "0.0"


@pytest.mark.parametrize("export", [export_run_json, export_run_csv])
def test_export_preserves_project_managed_files(tmp_path: Path, export) -> None:
    store = ProjectStore.create(tmp_path / "工程", "保护历史")
    case = profit_case()
    for run_id in ("first", "second"):
        store.save_run(case.problem, case.solution, task_id=run_id, run_id=run_id)
    for target in (
        store.directory / MANIFEST_FILENAME,
        store.run_path("first"),
        store.run_path("second"),
        store.directory / "runs" / ".." / PROJECT_LOCK_FILENAME,
    ):
        before = target.read_bytes()
        with pytest.raises(ExportError):
            export(store, "first", target)
        assert target.read_bytes() == before

    destination = store.directory / "导出" / "result"
    assert export(store, "first", destination) == destination
    assert destination.is_file()


def test_export_dispatch_checks_extension_and_replaces_atomically(tmp_path: Path) -> None:
    case = profit_case()
    store = ProjectStore.create(tmp_path / "工程", "原子导出")
    store.save_run(
        case.problem,
        case.solution,
        task_id="task-export",
        run_id="run-export",
    )
    target = tmp_path / "result.json"
    target.write_text("old", encoding="utf-8")
    export_run(store, "run-export", target)
    payload = reads_export(target)
    assert payload["run_id"] == "run-export"
    assert not list(tmp_path.glob(".result.json.*.tmp"))


def test_mip_export_keeps_nested_variable_units_and_incumbent(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "工程", "整数导出")
    case = profit_case()
    problem = MixedIntegerProblem(
        case.problem,
        integer_ids=("甲", "乙"),
        binary_ids=(),
    )
    solution = MixedIntegerSolution(
        solve_status=SolveStatus.OPTIMAL,
        metrics=Metrics(),
        values={"甲": 2.0, "乙": 2.0},
        objective=10.0,
        objective_unit="万元",
        incumbent=Incumbent({"甲": 2.0, "乙": 2.0}, 10.0),
        dual_bound=9.5,
        absolute_gap=0.5,
        mip_gap=0.05,
        node_count=3,
    )
    store.save_run(
        problem,
        solution,
        task_id="task-mip",
        run_id="run-mip",
    )

    output = tmp_path / "mip.csv"
    export_run_csv(store, "run-mip", output)
    rows = _csv_rows(output)
    assert {
        "section": "variable",
        "item": "甲",
        "value": "2.0",
        "unit": "批",
        "detail": "",
    } in rows
    assert {
        "section": "incumbent",
        "item": "乙",
        "value": "2.0",
        "unit": "批",
        "detail": "",
    } in rows
    assert {
        "section": "mixed_integer",
        "item": "node_count",
        "value": "3",
        "unit": "",
        "detail": "",
    } in rows


def test_nonlinear_and_fit_export_keep_specialized_fields(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "工程", "扩展导出")
    nonlinear_problem = NonlinearProblem(
        variables=(),
        initial=np.array([]),
        objective="x**2",
        constraints=(FormulaConstraint("范围", "x", ">=", 0.0, "件"),),
    )
    nonlinear_solution = NonlinearSolution(
        solve_status="local_converged",
        metrics=Metrics(),
        values={"x": 1.5},
        objective=2.25,
        objective_unit="元",
        stationarity_error=1e-8,
    )
    store.save_run(
        nonlinear_problem,
        nonlinear_solution,
        task_id="task-nonlinear",
        run_id="run-nonlinear",
    )

    fit_problem = CurveFitProblem(
        x=np.array([0.0, 1.0, 2.0]),
        y=np.array([1.0, 13.0, 5.0]),
        weights=np.array([1.0, 0.0, 1.0]),
        degree=1,
        parameters=(),
    )
    fit_solution = FitSolution(
        solve_status="fitted",
        metrics=Metrics(),
        parameters={"a": 2.0, "b": 1.0},
        predictions=np.array([1.0, 3.0, 5.0]),
        residuals=np.array([0.0, 10.0, 0.0]),
        rss=0.0,
        weighted_rss=0.0,
        rank=2,
        dof=1,
        sample_indices=(0, 2),
        warnings=("示例警告",),
    )
    store.save_run(
        fit_problem,
        fit_solution,
        task_id="task-fit",
        run_id="run-fit",
    )

    nonlinear_rows = _csv_rows(export_run_csv(store, "run-nonlinear", tmp_path / "nonlinear.csv"))
    assert {
        "section": "nonlinear",
        "item": "stationarity_error",
        "value": "1e-08",
        "unit": "",
        "detail": "",
    } in nonlinear_rows

    fit_rows = _csv_rows(export_run_csv(store, "run-fit", tmp_path / "fit.csv"))
    assert {
        "section": "parameter",
        "item": "a",
        "value": "2.0",
        "unit": "",
        "detail": "",
    } in fit_rows
    assert [
        (row["item"], row["value"], loads(row["detail"]))
        for row in fit_rows
        if row["section"] == "fit_sample"
    ] == [
        ("0", "1.0", {"residual": 0.0}),
        ("1", "3.0", {"residual": 10.0}),
        ("2", "5.0", {"residual": 0.0}),
    ]
    assert any(row["section"] == "warning" and row["value"] == "示例警告" for row in fit_rows)


def reads_export(path: Path):
    return loads(path.read_text(encoding="utf-8"), source=str(path))
