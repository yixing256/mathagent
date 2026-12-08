"""State-machine tests for cancellation, timeout, and process reaping."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest
from mathagent.core.contracts import (
    TERMINAL_TASK_STATES,
    TaskEvent,
    TaskSnapshot,
    TaskState,
)
from mathagent.core.lp_types import Metrics, Solution, SolveStatus
from mathagent.services.model_codec import encode_solution
from mathagent.services.tasks import TaskManager

from .helpers import profit_case


def _worker_script(tmp_path: Path) -> Path:
    payload = encode_solution(
        Solution(
            SolveStatus.OPTIMAL,
            Metrics(method="fake", raw_status=0),
            values={"甲": 2.0, "乙": 2.0},
            objective=10.0,
            objective_unit="万元",
        )
    )
    script = tmp_path / "worker.py"
    script.write_text(
        f"""
import json
import sys
import time

request = json.loads(sys.stdin.read())
mode = sys.argv[1]
if mode == "sleep":
    time.sleep(5)
if mode == "late-result":
    time.sleep(0.4)
if mode == "late-error":
    time.sleep(0.4)
if mode == "solver-error":
    response = {{
        "schema_version": 1,
        "type": "error",
        "run_id": request["run_id"],
        "error": {{"code": "solver_error", "message": "expected failure"}},
    }}
else:
    response = {{
        "schema_version": 1,
        "type": "result",
        "run_id": request["run_id"],
        "solution": {payload!r},
    }}
sys.stdout.buffer.write(
    (json.dumps(response, ensure_ascii=False) + "\\n").encode("utf-8")
)
sys.stdout.buffer.flush()
if mode == "result-then-linger":
    time.sleep(5)
if mode == "late-result":
    time.sleep(5)
""",
        encoding="utf-8",
    )
    return script


def _command(tmp_path: Path, mode: str) -> tuple[str, ...]:
    return (sys.executable, str(_worker_script(tmp_path)), mode)


def _wait_for_state(
    manager: TaskManager,
    task_id: str,
    states: set[TaskState],
    *,
    timeout: float = 3.0,
) -> TaskSnapshot:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = manager.get(task_id)
        if snapshot.state in states:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"task did not reach {states}: {manager.get(task_id)}")


def test_result_before_process_exit_finishes_once(tmp_path: Path) -> None:
    manager = TaskManager(
        worker_command=_command(tmp_path, "result-then-linger"),
        stop_grace_seconds=0.05,
        success_exit_grace_seconds=0.05,
    )
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=2.0)
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.state is TaskState.SUCCEEDED
        assert result.solution is not None
        terminal = [
            event
            for event in manager.history(initial.task_id)
            if event.state in TERMINAL_TASK_STATES
        ]
        assert len(terminal) == 1
        assert terminal[0].kind.value == "result"
    finally:
        manager.shutdown()


def test_process_exit_before_stdout_reader_still_returns_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mathagent.services import tasks

    decode = tasks._read_worker_message

    def delayed_decode(line: bytes, *, expected_run_id: str) -> tasks._WorkerMessage:
        time.sleep(0.75)
        return decode(line, expected_run_id=expected_run_id)

    monkeypatch.setattr(tasks, "_read_worker_message", delayed_decode)
    manager = TaskManager(worker_command=_command(tmp_path, "immediate"))
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=2.0)
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.state is TaskState.SUCCEEDED
        assert result.solution is not None
    finally:
        manager.shutdown()


def test_cancel_discards_late_result_and_emits_one_terminal(tmp_path: Path) -> None:
    manager = TaskManager(
        worker_command=_command(tmp_path, "late-result"),
        stop_grace_seconds=0.05,
        success_exit_grace_seconds=0.05,
    )
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=2.0)
        _wait_for_state(manager, initial.task_id, {TaskState.RUNNING})
        assert manager.cancel(initial.task_id) is True
        assert manager.cancel(initial.task_id) is True
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.state is TaskState.CANCELED
        terminal = [
            event
            for event in manager.history(initial.task_id)
            if event.state in TERMINAL_TASK_STATES
        ]
        assert len(terminal) == 1
        assert terminal[0].state is TaskState.CANCELED
        sequences = [event.sequence for event in manager.history(initial.task_id)]
        assert sequences == list(range(1, len(sequences) + 1))
    finally:
        manager.shutdown()


def test_cancel_discards_late_worker_error(tmp_path: Path) -> None:
    manager = TaskManager(
        worker_command=_command(tmp_path, "late-error"),
        stop_grace_seconds=0.05,
    )
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=2.0)
        _wait_for_state(manager, initial.task_id, {TaskState.RUNNING})
        manager.cancel(initial.task_id)
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.state is TaskState.CANCELED
    finally:
        manager.shutdown()


def test_timeout_is_not_reclassified_as_cancel(tmp_path: Path) -> None:
    manager = TaskManager(
        worker_command=_command(tmp_path, "sleep"),
        stop_grace_seconds=0.03,
    )
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=0.1)
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.state is TaskState.TIMED_OUT
        assert result.timed_out is True
        assert result.cancel_requested is False
    finally:
        manager.shutdown()


def test_worker_error_is_failed_without_result(tmp_path: Path) -> None:
    manager = TaskManager(worker_command=_command(tmp_path, "solver-error"))
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=2.0)
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.state is TaskState.FAILED
        assert result.error is not None and "expected failure" in result.error
        assert result.solution is None
    finally:
        manager.shutdown()


def test_shutdown_reaps_child_and_marks_task_canceled(tmp_path: Path) -> None:
    manager = TaskManager(worker_command=_command(tmp_path, "sleep"))
    initial = manager.submit(profit_case().problem, timeout_seconds=30.0)
    _wait_for_state(manager, initial.task_id, {TaskState.RUNNING})
    started = time.monotonic()
    manager.shutdown(timeout=0.3)
    assert time.monotonic() - started < 2.0
    assert manager.get(initial.task_id).state is TaskState.CANCELED
    assert manager.active_task_ids() == ()


def test_invalid_timeout_is_rejected_without_registering_a_task(
    tmp_path: Path,
) -> None:
    manager = TaskManager(worker_command=_command(tmp_path, "immediate"))
    try:
        with pytest.raises(ValueError, match="timeout_seconds"):
            manager.submit(profit_case().problem, timeout_seconds=0)
        assert manager.snapshots() == ()
        assert manager.active_task_ids() == ()
    finally:
        manager.shutdown()


def test_event_payloads_are_ordered_and_only_terminal_has_solution(
    tmp_path: Path,
) -> None:
    manager = TaskManager(worker_command=_command(tmp_path, "immediate"))
    events: list[TaskEvent] = []
    manager.add_event_listener(events.append)
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=2.0)
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.terminal
        deadline = time.monotonic() + 1.0
        while len(events) < result.sequence and time.monotonic() < deadline:
            time.sleep(0.01)
        assert [event.sequence for event in events] == list(range(1, result.sequence + 1))
        assert all(event.solution is None for event in events[:-1])
        assert events[-1].solution is not None
    finally:
        manager.shutdown()


def test_listener_delivery_is_serial_when_cancel_races_with_started(
    tmp_path: Path,
) -> None:
    manager = TaskManager(
        worker_command=_command(tmp_path, "sleep"),
        stop_grace_seconds=0.05,
    )
    events: list[TaskEvent] = []
    started_delivery = threading.Event()
    release_delivery = threading.Event()

    def listener(event: TaskEvent) -> None:
        events.append(event)
        if event.sequence == 2:
            started_delivery.set()
            release_delivery.wait(timeout=1.0)

    manager.add_event_listener(listener)
    try:
        initial = manager.submit(profit_case().problem, timeout_seconds=5.0)
        assert started_delivery.wait(timeout=2.0)
        assert manager.cancel(initial.task_id) is True
        assert [event.sequence for event in events] == [1, 2]

        release_delivery.set()
        result = manager.wait(initial.task_id, timeout=2.0)
        assert result.state is TaskState.CANCELED
        deadline = time.monotonic() + 1.0
        while len(events) < result.sequence and time.monotonic() < deadline:
            time.sleep(0.01)
        assert [event.sequence for event in events] == list(range(1, result.sequence + 1))
    finally:
        release_delivery.set()
        manager.shutdown()
