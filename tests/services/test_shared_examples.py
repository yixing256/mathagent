"""Contract tests for the three stable examples shared with B, C, D, and E."""

from __future__ import annotations

from pathlib import Path

import pytest
from mathagent.core.lp_types import Solution, SolveStatus
from mathagent.services.project_store import ProjectStore
from scripts.generate_a_examples import (
    CANCELED_RUN_ID,
    EXAMPLE_PROJECT_DIR,
    EXAMPLE_RUN_IDS,
    INFEASIBLE_RUN_ID,
    OPTIMAL_RUN_ID,
    generate_examples,
)


def _assert_example_contract(store: ProjectStore) -> None:
    assert store.manifest.project_id == "project-a-shared-runs"
    assert store.run_ids == EXAMPLE_RUN_IDS
    assert store.manifest.current_run_id == OPTIMAL_RUN_ID
    assert len(store.verify_runs()) == 3

    optimal = store.load_run(OPTIMAL_RUN_ID)
    optimal_solution = store.load_solution(OPTIMAL_RUN_ID)
    assert optimal.task_id == "task-a-optimal-100000"
    assert optimal.status == "succeeded"
    assert isinstance(optimal_solution, Solution)
    assert optimal_solution.solve_status is SolveStatus.OPTIMAL
    assert optimal_solution.values == {"甲": 2.0, "乙": 2.0}
    assert optimal_solution.objective == 10.0
    assert optimal_solution.objective_unit == "万元"
    assert optimal.input_snapshot is not None
    assert optimal.input_snapshot["time_hours"] == 4.0

    infeasible = store.load_run(INFEASIBLE_RUN_ID)
    infeasible_solution = store.load_solution(INFEASIBLE_RUN_ID)
    assert infeasible.status == "succeeded"
    assert isinstance(infeasible_solution, Solution)
    assert infeasible_solution.solve_status is SolveStatus.INFEASIBLE
    assert infeasible_solution.objective is None
    assert infeasible_solution.values == {}

    canceled = store.load_run(CANCELED_RUN_ID)
    assert canceled.task_id == "task-a-canceled-before-solve"
    assert canceled.status == "canceled"
    assert canceled.solution is None
    assert canceled.error == "用户取消"


def test_checked_in_shared_examples_open_and_decode() -> None:
    _assert_example_contract(ProjectStore.open(EXAMPLE_PROJECT_DIR))


def test_shared_examples_can_be_regenerated_in_an_empty_directory(
    tmp_path: Path,
) -> None:
    _assert_example_contract(generate_examples(tmp_path / "generated"))


def test_example_generator_refuses_to_overwrite(tmp_path: Path) -> None:
    output = tmp_path / "existing"
    output.mkdir()
    (output / "keep.txt").write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError, match="必须为空"):
        generate_examples(output)
