"""Cover the CSV producer, real worker, project reopen and export in one run."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from mathagent.core.lp_types import Solution
from mathagent.services.csv_import import read_table
from mathagent.services.export import export_run_json
from mathagent.services.model_templates.production import build_problem, default_spec
from mathagent.services.project_store import ProjectStore
from mathagent.services.tasks import TaskManager
from mathagent.solvers import solve

FIXTURES = Path(__file__).parent


@pytest.mark.parametrize("case", ["hours4", "hours3", "swapped_hours3", "fixed7", "infeasible"])
def test_import_worker_and_portable_run(tmp_path: Path, case: str) -> None:
    expected = json.loads((FIXTURES / "expected" / f"{case}.json").read_text(encoding="utf-8"))
    source = tmp_path / "生产.csv"
    source.write_bytes((FIXTURES / "cases" / f"{case}.csv").read_bytes())
    spec = default_spec()
    model = build_problem(
        read_table(source, spec), spec, expected["total_hours"], expected["fixed_income"]
    )
    manager = TaskManager()
    try:
        ticket = manager.submit(model)
        result = manager.wait(ticket.task_id, timeout=30)
        assert isinstance(result.solution, Solution), result.error
        assert result.solution.solve_status == expected["status"]
        assert result.solution.objective == pytest.approx(expected["objective_value"])
        assert result.solution.values == (expected["solution"] or {})
        store = ProjectStore.create(tmp_path / "工程", case)
        store.save_run(model, result.solution, task_id=ticket.task_id, run_id=ticket.run_id)
    finally:
        manager.shutdown()
    source.unlink()
    reopened = ProjectStore.open(store.directory)
    assert solve(reopened.load_problem(ticket.run_id)).solve_status == expected["status"]
    exported = export_run_json(reopened, ticket.run_id, tmp_path / "结果.json")
    record = json.loads(exported.read_text(encoding="utf-8"))
    assert record["solution"]["objective"] == expected["objective_value"]


def test_skipped_missing_rows_can_be_solved() -> None:
    spec = replace(default_spec(), missing_policy="skip_row")
    table = read_table(FIXTURES.parent / "data" / "missing_value.csv", spec)
    assert table.issues
    result = solve(build_problem(table, spec, 4))
    assert result.solve_status == "optimal"
    assert result.values == {"甲": 2.0}
