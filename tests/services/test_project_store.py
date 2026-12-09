"""Acceptance tests for durable project save and reopen behavior."""

from __future__ import annotations

import multiprocessing
import shutil
import time
from pathlib import Path
from threading import Barrier

import pytest
from mathagent.core.contracts import TaskState
from mathagent.core.lp_types import SolveStatus
from mathagent.services._jsonio import dumps, read_json_object
from mathagent.services.project_store import (
    MANIFEST_FILENAME,
    ProjectExistsError,
    ProjectFormatError,
    ProjectStore,
    RunExistsError,
    run_record_to_payload,
)

from .helpers import profit_case


def _save_from_process(directory: Path, run_id: str, ready: Barrier) -> None:
    def slow_replace(source: Path, target: Path) -> None:
        time.sleep(0.1)
        source.replace(target)

    store = ProjectStore.open(directory, manifest_replacer=slow_replace)
    case = profit_case()
    ready.wait(timeout=30)
    store.save_run(case.problem, case.solution, task_id=run_id, run_id=run_id)
    store.append_explanation("baseline", {"run_id": "baseline", "text": run_id})


def test_concurrent_processes_preserve_runs_and_explanations(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path, "并发工程")
    case = profit_case()
    baseline = store.save_run(case.problem, case.solution, task_id="task-first", run_id="baseline")
    context = multiprocessing.get_context("spawn")
    ready = context.Barrier(2)
    processes = [
        context.Process(target=_save_from_process, args=(tmp_path, run_id, ready))
        for run_id in ("run-a", "run-b")
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=40)
            assert process.exitcode == 0
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()

    store.set_current_run("run-a")
    reopened = ProjectStore.open(tmp_path)
    assert set(reopened.run_ids) == {"baseline", "run-a", "run-b"}
    assert reopened.load_current_run().run_id == "run-a"
    record = reopened.load_run("baseline")
    assert record.problem == baseline.problem
    assert record.solution == baseline.solution
    assert sorted(item["text"] for item in record.explanations) == ["run-a", "run-b"]


def test_explanation_rejects_other_run_id(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path, "解释关联")
    case = profit_case()
    store.save_run(case.problem, case.solution, task_id="task-first", run_id="run-first")
    with pytest.raises(ValueError, match="run_id"):
        store.append_explanation("run-first", {"run_id": "run-other", "text": "错误关联"})
    assert not store.load_run("run-first").explanations


def test_two_runs_keep_independent_full_precision_results(tmp_path: Path) -> None:
    first = profit_case(100_000.0)
    second = profit_case(80_000.00000000001)
    store = ProjectStore.create(tmp_path / "建模小组 甲队", "利润优化")

    first_record = store.save_run(
        first.problem,
        first.solution,
        task_id="task-first",
        run_id="run-first",
        input_snapshot={"source": "原始产量.csv", "rows": [["甲", 2]]},
    )
    store.save_run(
        second.problem,
        second.solution,
        task_id="task-second",
        run_id="run-second",
    )

    assert first_record.run_id == "run-first"
    assert store.manifest.run_ids == ("run-first", "run-second")
    assert store.manifest.current_run_id == "run-second"
    loaded_first = store.load_solution("run-first")
    loaded_second = store.load_solution("run-second")
    assert loaded_first is not None and loaded_first.objective == 100_000.0
    assert loaded_second is not None
    assert loaded_second.objective == 80_000.00000000001
    assert store.load_run("run-first").input_snapshot == {
        "source": "原始产量.csv",
        "rows": [["甲", 2]],
    }


def test_project_can_move_to_chinese_path_after_source_file_removed(
    tmp_path: Path,
) -> None:
    case = profit_case(100_000.0)
    original_source = tmp_path / "原始数据.csv"
    original_source.write_text("甲,2\n乙,2\n", encoding="utf-8")
    store = ProjectStore.create(tmp_path / "工程", "可搬移工程")
    store.save_run(
        case.problem,
        case.solution,
        task_id="task-copy",
        run_id="run-copy",
        input_snapshot={"source_name": original_source.name, "content": "甲,2\n乙,2\n"},
    )

    copied = tmp_path / "建模小组 甲队" / "工程副本"
    shutil.copytree(store.directory, copied)
    original_source.unlink()
    reopened = ProjectStore.open(copied)

    solution = reopened.load_solution("run-copy")
    assert solution is not None
    assert solution.objective == 100_000.0
    assert reopened.load_problem("run-copy").variables[0].id == "甲"


def test_manifest_failure_keeps_previous_run_readable(tmp_path: Path) -> None:
    case = profit_case(100_000.0)
    directory = tmp_path / "工程"
    store = ProjectStore.create(directory, "回退测试")
    store.save_run(
        case.problem,
        case.solution,
        task_id="task-first",
        run_id="run-first",
    )

    def fail_replace(source: Path, destination: Path) -> None:
        raise OSError(f"injected manifest failure: {destination.name}")

    broken = ProjectStore.open(directory, manifest_replacer=fail_replace)
    with pytest.raises(OSError, match="injected"):
        broken.save_run(
            case.problem,
            case.solution,
            task_id="task-second",
            run_id="run-second",
        )

    assert broken.manifest.run_ids == ("run-first",)
    assert broken.load_solution("run-first").objective == 100_000.0
    reopened = ProjectStore.open(directory)
    assert reopened.manifest.run_ids == ("run-first",)
    assert not reopened.run_path("run-second").exists()


def test_cancelled_run_does_not_replace_current_success(tmp_path: Path) -> None:
    case = profit_case(10.0)
    store = ProjectStore.create(tmp_path / "工程", "取消测试")
    store.save_run(
        case.problem,
        case.solution,
        task_id="task-success",
        run_id="run-success",
    )
    store.save_run(
        case.problem,
        None,
        task_id="task-cancel",
        run_id="run-cancel",
        status=TaskState.CANCELED,
        error="用户取消",
    )

    assert store.manifest.run_ids == ("run-success", "run-cancel")
    assert store.manifest.current_run_id == "run-success"
    assert store.load_run("run-cancel").status == "canceled"


def test_existing_run_id_and_traversal_are_rejected(tmp_path: Path) -> None:
    case = profit_case()
    store = ProjectStore.create(tmp_path / "工程", "路径测试")
    store.save_run(
        case.problem,
        case.solution,
        task_id="task-once",
        run_id="run-once",
    )

    with pytest.raises(RunExistsError):
        store.save_run(
            case.problem,
            case.solution,
            task_id="task-twice",
            run_id="run-once",
        )
    with pytest.raises(ValueError, match="run_id"):
        store.save_run(
            case.problem,
            case.solution,
            task_id="task-bad",
            run_id="../escape",
        )


def test_project_create_does_not_overwrite_manifest(tmp_path: Path) -> None:
    directory = tmp_path / "工程"
    ProjectStore.create(directory, "第一份")
    with pytest.raises(ProjectExistsError):
        ProjectStore.create(directory, "第二份")


def test_corrupt_or_incompatible_manifest_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "工程"
    store = ProjectStore.create(directory, "格式测试")
    payload = run_record_to_payload(
        store.save_run(
            profit_case().problem,
            profit_case().solution,
            task_id="task-format",
            run_id="run-format",
        )
    )
    manifest_path = directory / MANIFEST_FILENAME
    manifest = ProjectStore.open(directory)
    assert manifest.manifest.run_ids == ("run-format",)
    manifest_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ProjectFormatError):
        ProjectStore.open(directory)
    assert payload["kind"] == "mathagent.run_record"


@pytest.mark.parametrize("content", ["[]", "{not-json"])
def test_manifest_read_errors_use_project_format_error(
    tmp_path: Path,
    content: str,
) -> None:
    directory = tmp_path / "工程"
    ProjectStore.create(directory, "清单异常")
    (directory / MANIFEST_FILENAME).write_text(content, encoding="utf-8")

    with pytest.raises(ProjectFormatError):
        ProjectStore.open(directory)


def test_run_record_read_errors_use_project_format_error(tmp_path: Path) -> None:
    case = profit_case()
    store = ProjectStore.create(tmp_path / "工程", "运行异常")
    store.save_run(
        case.problem,
        case.solution,
        task_id="task-bad-record",
        run_id="run-bad-record",
    )
    store.run_path("run-bad-record").write_text("[]", encoding="utf-8")

    with pytest.raises(ProjectFormatError):
        store.load_run("run-bad-record")


def test_missing_or_incompatible_run_content_uses_project_format_error(
    tmp_path: Path,
) -> None:
    store = ProjectStore.create(tmp_path / "工程", "记录内容异常")
    case = profit_case()
    store.save_run(
        case.problem,
        case.solution,
        task_id="task-record-content",
        run_id="run-record-content",
    )

    payload = read_json_object(store.run_path("run-record-content"))
    problem = payload.get("problem")
    assert isinstance(problem, dict)
    problem["schema_version"] = 999
    store.run_path("run-record-content").write_text(
        dumps(payload),
        encoding="utf-8",
    )
    with pytest.raises(ProjectFormatError):
        store.load_problem("run-record-content")

    store.run_path("run-record-content").unlink()
    with pytest.raises(ProjectFormatError):
        store.load_run("run-record-content")


def test_infeasible_solution_is_a_successful_task_record(tmp_path: Path) -> None:
    case = profit_case()
    infeasible = case.solution.__class__(
        solve_status=SolveStatus.INFEASIBLE,
        metrics=case.solution.metrics,
        objective=None,
        objective_unit="万元",
    )
    store = ProjectStore.create(tmp_path / "工程", "无解")
    store.save_run(
        case.problem,
        infeasible,
        task_id="task-infeasible",
        run_id="run-infeasible",
    )
    assert store.manifest.current_run_id == "run-infeasible"
    loaded = store.load_solution("run-infeasible")
    assert loaded is not None
    assert loaded.objective is None
