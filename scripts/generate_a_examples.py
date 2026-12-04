"""Generate the shared A-run examples used by the UI, AI, and solver roles."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Final

import numpy as np
from mathagent.core.contracts import JsonObject, TaskState
from mathagent.core.lp_types import (
    Constraint,
    Diagnostic,
    Metrics,
    Problem,
    Solution,
    SolveOptions,
    SolveStatus,
    Variable,
)
from mathagent.services.project_store import ProjectStore

ROOT: Final[Path] = Path(__file__).resolve().parents[1]
EXAMPLE_PROJECT_DIR: Final[Path] = ROOT / "examples" / "a-shared-runs"

OPTIMAL_RUN_ID: Final[str] = "run-a-optimal-100000"
INFEASIBLE_RUN_ID: Final[str] = "run-a-infeasible-negative-hours"
CANCELED_RUN_ID: Final[str] = "run-a-canceled-before-solve"

OPTIMAL_TASK_ID: Final[str] = "task-a-optimal-100000"
INFEASIBLE_TASK_ID: Final[str] = "task-a-infeasible-negative-hours"
CANCELED_TASK_ID: Final[str] = "task-a-canceled-before-solve"

EXAMPLE_RUN_IDS: Final[tuple[str, ...]] = (
    OPTIMAL_RUN_ID,
    INFEASIBLE_RUN_ID,
    CANCELED_RUN_ID,
)


def _problem(time_hours: float) -> Problem:
    return Problem(
        variables=(
            Variable("甲", "批", lower=0),
            Variable("乙", "批", lower=0),
        ),
        objective=np.array([3.0, 2.0]),
        matrix=np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]]),
        constraints=(
            Constraint("甲上限", "<=", "批"),
            Constraint("乙上限", "<=", "批"),
            Constraint("机时", "<=", "小时"),
        ),
        rhs=np.array([2.0, 3.0, time_hours]),
        direction="max",
        objective_unit="万元",
    )


def _snapshot(time_hours: float) -> JsonObject:
    return {
        "source_name": "车间生产.csv",
        "columns": ["产品", "每批利润", "每批机时", "最多能卖几批"],
        "rows": [
            ["甲", 3.0, 1.0, 2.0],
            ["乙", 2.0, 1.0, 3.0],
        ],
        "time_hours": time_hours,
        "note": "允许按半批生产；目标单位为万元。",
    }


def _optimal_solution() -> Solution:
    metrics = Metrics(
        compile_seconds=0.0008,
        solve_seconds=0.0012,
        verify_seconds=0.0003,
        iterations=2,
        backend_version=None,
        method="highs-ds",
        raw_status=0,
        raw_message="optimal",
    )
    diagnostics = (
        Diagnostic("甲上限", "constraint", "批", 2.0, 2.0, 0.0, None, 0.0, 1e-7),
        Diagnostic("乙上限", "constraint", "批", 2.0, 3.0, 1.0, None, 0.0, 1e-7),
        Diagnostic("机时", "constraint", "小时", 4.0, 4.0, 0.0, None, 0.0, 1e-7),
        Diagnostic("甲", "lower_bound", "批", 2.0, 0.0, 2.0, None, 0.0, 1e-7),
        Diagnostic("乙", "lower_bound", "批", 2.0, 0.0, 2.0, None, 0.0, 1e-7),
    )
    return Solution(
        solve_status=SolveStatus.OPTIMAL,
        metrics=metrics,
        values={"甲": 2.0, "乙": 2.0},
        objective=10.0,
        objective_unit="万元",
        diagnostics=diagnostics,
        issues=(),
        max_violation=0.0,
    )


def _infeasible_solution() -> Solution:
    return Solution(
        solve_status=SolveStatus.INFEASIBLE,
        metrics=Metrics(
            compile_seconds=0.0006,
            solve_seconds=0.0002,
            verify_seconds=0.0001,
            iterations=0,
            backend_version=None,
            method="highs-ds",
            raw_status=2,
            raw_message="infeasible",
        ),
        values={},
        objective=None,
        objective_unit="万元",
        diagnostics=(),
        issues=(),
        max_violation=None,
    )


def generate_examples(output_dir: str | Path = EXAMPLE_PROJECT_DIR) -> ProjectStore:
    """Create the three examples in a new or empty project directory."""
    output = Path(output_dir)
    if output.exists():
        if not output.is_dir():
            raise FileExistsError(f"样例输出路径不是文件夹: {output}")
        if any(output.iterdir()):
            raise FileExistsError(f"样例输出目录必须为空: {output}")

    store = ProjectStore.create(
        output,
        "A 共享运行样例",
        project_id="project-a-shared-runs",
    )
    options = SolveOptions(time_limit_seconds=30.0)
    store.save_run(
        _problem(time_hours=4.0),
        _optimal_solution(),
        task_id=OPTIMAL_TASK_ID,
        run_id=OPTIMAL_RUN_ID,
        options=options,
        input_snapshot=_snapshot(time_hours=4.0),
        make_current=True,
    )
    store.save_run(
        _problem(time_hours=-1.0),
        _infeasible_solution(),
        task_id=INFEASIBLE_TASK_ID,
        run_id=INFEASIBLE_RUN_ID,
        options=options,
        input_snapshot=_snapshot(time_hours=-1.0),
        make_current=False,
    )
    store.save_run(
        _problem(time_hours=4.0),
        None,
        task_id=CANCELED_TASK_ID,
        run_id=CANCELED_RUN_ID,
        options=options,
        input_snapshot=_snapshot(time_hours=4.0),
        status=TaskState.CANCELED,
        error="用户取消",
        make_current=False,
    )
    return store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=EXAMPLE_PROJECT_DIR,
        help="new or empty project directory (default: examples/a-shared-runs)",
    )
    args = parser.parse_args(argv)
    try:
        store = generate_examples(args.output)
    except (FileExistsError, OSError, ValueError) as error:
        print(f"生成 A 示例失败：{error}", file=sys.stderr)
        return 1
    print(f"examples: {store.directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
