"""Background solver tasks with cancellation, timeout, and stale-result safety."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from math import isfinite
from typing import Final, Literal, TypeAlias

from mathagent.core.contracts import (
    ACTIVE_TASK_STATES,
    TERMINAL_TASK_STATES,
    JsonObject,
    TaskEvent,
    TaskEventKind,
    TaskSnapshot,
    TaskState,
    new_id,
    utc_now,
)
from mathagent.services._jsonio import dumps, loads, require_object, safe_identifier
from mathagent.services.model_codec import (
    AnyOptions,
    ModelCodecError,
    ModelInput,
    decode_solution,
    encode_model,
    encode_options,
)
from mathagent.services.solver_worker import WORKER_PROTOCOL_VERSION

EventListener: TypeAlias = Callable[[TaskEvent], None]

DEFAULT_TASK_TIMEOUT_SECONDS: Final[float] = 35.0
DEFAULT_STOP_GRACE_SECONDS: Final[float] = 0.5
DEFAULT_SUCCESS_EXIT_GRACE_SECONDS: Final[float] = 0.5
MAX_WORKER_LINE_BYTES: Final[int] = 32 * 1024 * 1024
MAX_STDERR_BYTES: Final[int] = 64 * 1024


@dataclass(slots=True)
class _TaskControl:
    task_id: str
    run_id: str
    state: TaskState = TaskState.QUEUED
    sequence: int = 0
    submitted_at: str = field(default_factory=utc_now)
    started_at: str | None = None
    finished_at: str | None = None
    cancel_requested: bool = False
    timed_out: bool = False
    error: str | None = None
    solution: object | None = None
    stop_requested_at: float | None = None
    process: subprocess.Popen[bytes] | None = None
    listener: EventListener | None = None
    terminal_event: threading.Event = field(default_factory=threading.Event)


@dataclass(frozen=True, slots=True)
class _WorkerMessage:
    kind: Literal["result", "error", "protocol"]
    message: str = ""
    solution: object | None = None


@dataclass(frozen=True, slots=True)
class _EventDelivery:
    event: TaskEvent
    listeners: tuple[EventListener, ...]
    task_listener: EventListener | None


def default_worker_command() -> tuple[str, ...]:
    """Return the source or frozen-application worker launch command."""
    if getattr(sys, "frozen", False):
        return (sys.executable, "--solver-worker")
    return (sys.executable, "-m", "mathagent.services.solver_worker")


def _positive_seconds(value: float, *, field: str) -> float:
    number = float(value)
    if not isfinite(number) or number <= 0.0:
        raise ValueError(f"{field} 必须是正的有限秒数")
    return number


def _snapshot(control: _TaskControl) -> TaskSnapshot:
    return TaskSnapshot(
        task_id=control.task_id,
        run_id=control.run_id,
        state=control.state,
        sequence=control.sequence,
        submitted_at=control.submitted_at,
        started_at=control.started_at,
        finished_at=control.finished_at,
        cancel_requested=control.cancel_requested,
        timed_out=control.timed_out,
        error=control.error,
        solution=control.solution,
    )


def _request_object(
    task_id: str,
    run_id: str,
    problem: ModelInput,
    options: AnyOptions | None,
) -> JsonObject:
    return {
        "schema_version": WORKER_PROTOCOL_VERSION,
        "task_id": task_id,
        "run_id": run_id,
        "problem": encode_model(problem),
        "options": encode_options(options),
    }


def _start_process(command: Sequence[str]) -> subprocess.Popen[bytes]:
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        return subprocess.Popen(
            tuple(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            creationflags=subprocess.CREATE_NO_WINDOW,
            startupinfo=startupinfo,
        )
    return subprocess.Popen(
        tuple(command),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )


def _terminate_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=0.5)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        process.kill()
        process.wait(timeout=0.5)
    except (OSError, subprocess.TimeoutExpired):
        return


def _write_request(
    process: subprocess.Popen[bytes],
    payload: bytes,
) -> None:
    try:
        if process.stdin is None:
            return
        process.stdin.write(payload)
        process.stdin.flush()
    except (BrokenPipeError, OSError):
        return
    finally:
        with suppress(OSError):
            if process.stdin is not None:
                process.stdin.close()


def _read_worker_message(line: bytes, *, expected_run_id: str) -> _WorkerMessage:
    if not line:
        return _WorkerMessage("protocol", "worker stdout 出现空行")
    if len(line) > MAX_WORKER_LINE_BYTES:
        return _WorkerMessage("protocol", "worker 响应超过 32 MiB 上限")
    try:
        text = line.decode("utf-8")
        payload = require_object(loads(text, source="worker output"), field="worker output")
    except (UnicodeError, ValueError) as decode_error:
        return _WorkerMessage(
            "protocol",
            f"worker 响应不是有效 UTF-8 JSON: {decode_error}",
        )

    version = payload.get("schema_version")
    run_id = payload.get("run_id")
    kind = payload.get("type")
    if version != WORKER_PROTOCOL_VERSION:
        return _WorkerMessage("protocol", "worker 响应协议版本不匹配")
    if run_id != expected_run_id:
        return _WorkerMessage("protocol", "worker 响应 run_id 不匹配")
    if kind == "result":
        try:
            solution = decode_solution(payload.get("solution"))
        except (ModelCodecError, TypeError) as solution_error:
            return _WorkerMessage("protocol", f"worker 结果无法解码: {solution_error}")
        return _WorkerMessage("result", solution=solution)
    if kind == "error":
        try:
            error_payload = require_object(payload.get("error"), field="worker error")
        except ValueError as caught:
            return _WorkerMessage("protocol", str(caught))
        code = error_payload.get("code")
        message = error_payload.get("message")
        if not isinstance(code, str) or not isinstance(message, str):
            return _WorkerMessage("protocol", "worker 错误响应字段不完整")
        return _WorkerMessage("error", f"{code}: {message}")
    return _WorkerMessage("protocol", f"worker 响应类型不受支持: {kind}")


def _read_stdout(
    process: subprocess.Popen[bytes],
    expected_run_id: str,
    messages: queue.SimpleQueue[_WorkerMessage],
    finished: threading.Event,
) -> None:
    try:
        stream = process.stdout
        if stream is None:
            messages.put(_WorkerMessage("protocol", "worker stdout 不可用"))
            return
        while True:
            line = stream.readline(MAX_WORKER_LINE_BYTES + 1)
            if not line:
                break
            if not line.endswith(b"\n"):
                messages.put(_WorkerMessage("protocol", "worker 响应缺少行结束符"))
                continue
            messages.put(
                _read_worker_message(
                    line.rstrip(b"\r\n"),
                    expected_run_id=expected_run_id,
                )
            )
    except (OSError, ValueError) as error:
        messages.put(_WorkerMessage("protocol", f"读取 worker stdout 失败: {error}"))
    finally:
        finished.set()


def _read_stderr(
    process: subprocess.Popen[bytes],
    sink: bytearray,
) -> None:
    try:
        stream = process.stderr
        if stream is None:
            return
        while True:
            chunk = stream.read(8192)
            if not chunk:
                return
            remaining = MAX_STDERR_BYTES - len(sink)
            if remaining > 0:
                sink.extend(chunk[:remaining])
    except (OSError, ValueError):
        return


class TaskManager:
    """Manage solver subprocesses without importing Qt.

    ``cancel`` first changes the task to ``stopping``. The child is terminated
    only after the configured grace period, and a solver result that arrives
    after cancellation is deliberately discarded.
    """

    def __init__(
        self,
        *,
        worker_command: Sequence[str] | None = None,
        stop_grace_seconds: float = DEFAULT_STOP_GRACE_SECONDS,
        success_exit_grace_seconds: float = DEFAULT_SUCCESS_EXIT_GRACE_SECONDS,
    ) -> None:
        self._command = tuple(worker_command or default_worker_command())
        if not self._command:
            raise ValueError("worker_command 不能为空")
        self._stop_grace = _positive_seconds(
            stop_grace_seconds,
            field="stop_grace_seconds",
        )
        self._success_exit_grace = _positive_seconds(
            success_exit_grace_seconds,
            field="success_exit_grace_seconds",
        )
        self._lock = threading.RLock()
        self._controls: dict[str, _TaskControl] = {}
        self._events: queue.SimpleQueue[TaskEvent] = queue.SimpleQueue()
        self._history: deque[TaskEvent] = deque(maxlen=2000)
        self._listeners: list[EventListener] = []
        self._pending_deliveries: deque[_EventDelivery] = deque()
        self._delivery_active = False
        self._shutting_down = False

    def add_event_listener(self, listener: EventListener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def submit(
        self,
        problem: ModelInput,
        options: AnyOptions | None = None,
        *,
        run_id: str | None = None,
        timeout_seconds: float = DEFAULT_TASK_TIMEOUT_SECONDS,
        on_event: EventListener | None = None,
    ) -> TaskSnapshot:
        """Start a worker asynchronously and return its initial snapshot."""
        timeout = _positive_seconds(timeout_seconds, field="timeout_seconds")
        with self._lock:
            if self._shutting_down:
                raise RuntimeError("任务管理器正在关闭")
            chosen_run_id = safe_identifier(
                run_id or new_id("run"),
                field="run_id",
            )
            task_id = safe_identifier(new_id("task"), field="task_id")
            control = _TaskControl(
                task_id=task_id,
                run_id=chosen_run_id,
                listener=on_event,
            )
            self._controls[task_id] = control
            self._apply_event_locked(
                control,
                TaskEventKind.SUBMITTED,
                TaskState.QUEUED,
            )
            initial = _snapshot(control)
        self._publish_pending()
        thread = threading.Thread(
            target=self._monitor,
            args=(control, problem, options, timeout),
            name=f"mathagent-{task_id}",
            daemon=True,
        )
        try:
            thread.start()
        except RuntimeError as error:
            self._finish(
                control,
                TaskState.FAILED,
                TaskEventKind.FAILED,
                error=f"无法启动后台线程: {error}",
            )
        return initial

    def get(self, task_id: str) -> TaskSnapshot:
        with self._lock:
            control = self._controls.get(task_id)
            if control is None:
                raise KeyError(f"未知任务: {task_id}")
            return _snapshot(control)

    def snapshots(self, *, active_only: bool = False) -> tuple[TaskSnapshot, ...]:
        with self._lock:
            return tuple(
                _snapshot(control)
                for control in self._controls.values()
                if not active_only or control.state in ACTIVE_TASK_STATES
            )

    def active_task_ids(self) -> tuple[str, ...]:
        return tuple(snapshot.task_id for snapshot in self.snapshots(active_only=True))

    def poll_event(self, *, timeout: float | None = None) -> TaskEvent:
        if timeout is None:
            return self._events.get()
        return self._events.get(timeout=timeout)

    def history(self, task_id: str | None = None) -> tuple[TaskEvent, ...]:
        with self._lock:
            if task_id is None:
                return tuple(self._history)
            return tuple(event for event in self._history if event.task_id == task_id)

    def wait(self, task_id: str, timeout: float | None = None) -> TaskSnapshot:
        with self._lock:
            control = self._controls.get(task_id)
            if control is None:
                raise KeyError(f"未知任务: {task_id}")
        control.terminal_event.wait(timeout)
        with self._lock:
            return _snapshot(control)

    def cancel(self, task_id: str) -> bool:
        """Request stop and return whether this task was still active."""
        changed = False
        with self._lock:
            control = self._controls.get(task_id)
            if control is None:
                raise KeyError(f"未知任务: {task_id}")
            if control.state in TERMINAL_TASK_STATES or control.timed_out:
                return False
            control.cancel_requested = True
            if control.stop_requested_at is None:
                control.stop_requested_at = time.perf_counter()
            if control.state is not TaskState.STOPPING:
                self._apply_event_locked(
                    control,
                    TaskEventKind.STOP_REQUESTED,
                    TaskState.STOPPING,
                    message="正在停止计算",
                )
                changed = True
        if changed:
            self._publish_pending()
        return True

    def shutdown(self, timeout: float = 3.0) -> None:
        """Stop all children and wait briefly for pipe readers to finish."""
        with self._lock:
            self._shutting_down = True
            controls = tuple(self._controls.values())
        for control in controls:
            if control.state in TERMINAL_TASK_STATES:
                continue
            try:
                self.cancel(control.task_id)
            except KeyError:
                continue
        deadline = time.perf_counter() + max(0.0, timeout)
        for control in controls:
            remaining = max(0.0, deadline - time.perf_counter())
            control.terminal_event.wait(remaining)
        for control in controls:
            process = control.process
            if process is not None:
                _terminate_process(process)
            if control.state not in TERMINAL_TASK_STATES:
                self._finish(
                    control,
                    TaskState.CANCELED,
                    TaskEventKind.CANCELED,
                    message="程序关闭，任务已停止",
                )

    def close(self) -> None:
        self.shutdown()

    def _monitor(
        self,
        control: _TaskControl,
        problem: ModelInput,
        options: AnyOptions | None,
        timeout_seconds: float,
    ) -> None:
        process: subprocess.Popen[bytes] | None = None
        writer: threading.Thread | None = None
        stdout_reader: threading.Thread | None = None
        stderr_reader: threading.Thread | None = None
        stdout_finished = threading.Event()
        messages: queue.SimpleQueue[_WorkerMessage] = queue.SimpleQueue()
        stderr_sink = bytearray()
        terminal_at: float | None = None
        exit_seen_at: float | None = None
        deadline = time.perf_counter() + timeout_seconds

        try:
            if self._should_cancel_immediately(control):
                self._finish(
                    control,
                    TaskState.CANCELED,
                    TaskEventKind.CANCELED,
                    message="任务在启动前已取消",
                )
                return
            self._transition(
                control,
                TaskEventKind.STARTED,
                TaskState.RUNNING,
                message="计算已开始",
            )
            try:
                request = _request_object(
                    control.task_id,
                    control.run_id,
                    problem,
                    options,
                )
                payload = f"{dumps(request, indent=None)}\n".encode()
            except (ModelCodecError, TypeError, ValueError) as error:
                self._finish(
                    control,
                    TaskState.FAILED,
                    TaskEventKind.FAILED,
                    error=f"无法序列化计算请求: {error}",
                )
                return
            if self._should_cancel_immediately(control):
                self._finish(
                    control,
                    TaskState.CANCELED,
                    TaskEventKind.CANCELED,
                    message="任务在启动前已取消",
                )
                return
            try:
                process = _start_process(self._command)
            except OSError as error:
                self._finish(
                    control,
                    TaskState.FAILED,
                    TaskEventKind.FAILED,
                    error=f"无法启动求解进程: {error}",
                )
                return
            with self._lock:
                control.process = process

            writer = threading.Thread(
                target=_write_request,
                args=(process, payload),
                name=f"mathagent-{control.task_id}-stdin",
                daemon=True,
            )
            stdout_reader = threading.Thread(
                target=_read_stdout,
                args=(process, control.run_id, messages, stdout_finished),
                name=f"mathagent-{control.task_id}-stdout",
                daemon=True,
            )
            stderr_reader = threading.Thread(
                target=_read_stderr,
                args=(process, stderr_sink),
                name=f"mathagent-{control.task_id}-stderr",
                daemon=True,
            )
            writer.start()
            stdout_reader.start()
            stderr_reader.start()

            while True:
                self._drain_worker_messages(control, messages)
                with self._lock:
                    terminal = control.state in TERMINAL_TASK_STATES
                    stop_requested = control.cancel_requested or control.timed_out
                    stop_at = control.stop_requested_at
                now = time.perf_counter()

                if terminal and terminal_at is None:
                    terminal_at = now
                if not terminal and now >= deadline:
                    with self._lock:
                        cancelled = control.cancel_requested
                    if not cancelled:
                        self._request_timeout(control)
                        stop_requested = True
                        stop_at = control.stop_requested_at

                if process.poll() is None:
                    if stop_requested and stop_at is not None:
                        if now - stop_at >= self._stop_grace:
                            _terminate_process(process)
                    elif terminal_at is not None and now - terminal_at >= self._success_exit_grace:
                        _terminate_process(process)
                elif exit_seen_at is None:
                    exit_seen_at = now

                if process.poll() is not None and stdout_finished.is_set():
                    self._drain_worker_messages(control, messages)
                    if self._terminal(control):
                        break
                    with self._lock:
                        canceled = control.cancel_requested
                        timed_out = control.timed_out
                    if canceled:
                        self._finish(
                            control,
                            TaskState.CANCELED,
                            TaskEventKind.CANCELED,
                            message="计算已取消",
                        )
                    elif timed_out:
                        self._finish(
                            control,
                            TaskState.TIMED_OUT,
                            TaskEventKind.TIMED_OUT,
                            error=f"计算超过 {timeout_seconds:g} 秒，已停止",
                        )
                    else:
                        exit_code = process.returncode
                        self._finish(
                            control,
                            TaskState.FAILED,
                            TaskEventKind.FAILED,
                            error=f"求解进程未返回结果（退出码 {exit_code}）",
                        )
                    break

                if (
                    process.poll() is not None
                    and not stdout_finished.is_set()
                    and exit_seen_at is not None
                    and now - exit_seen_at > 0.5
                ):
                    self._finish(
                        control,
                        TaskState.FAILED,
                        TaskEventKind.FAILED,
                        error="求解进程已退出，但输出管道未正常关闭",
                    )
                    break
                time.sleep(0.01)
        except Exception as error:
            self._finish(
                control,
                TaskState.FAILED,
                TaskEventKind.FAILED,
                error=f"后台任务异常: {type(error).__name__}: {error}",
            )
        finally:
            if process is not None:
                if self._terminal(control) and process.poll() is None:
                    _terminate_process(process)
                _terminate_process(process)
            for thread in (writer, stdout_reader, stderr_reader):
                if thread is not None and thread.is_alive():
                    thread.join(timeout=0.2)
            if stderr_sink and not self._terminal(control):
                stderr_text = bytes(stderr_sink).decode("utf-8", errors="replace").strip()
                self._finish(
                    control,
                    TaskState.FAILED,
                    TaskEventKind.FAILED,
                    error=stderr_text[-2000:] or "求解进程异常退出",
                )
            with self._lock:
                control.process = None

    def _drain_worker_messages(
        self,
        control: _TaskControl,
        messages: queue.SimpleQueue[_WorkerMessage],
    ) -> None:
        while True:
            try:
                message = messages.get_nowait()
            except queue.Empty:
                return
            with self._lock:
                if control.state in TERMINAL_TASK_STATES:
                    continue
                canceled = control.cancel_requested
                timed_out = control.timed_out
            if canceled or timed_out:
                continue
            if message.kind == "result":
                if message.solution is None:
                    continue
                self._finish(
                    control,
                    TaskState.SUCCEEDED,
                    TaskEventKind.RESULT,
                    solution=message.solution,
                    message="计算完成",
                    reject_stopped=True,
                )
            elif message.kind == "error":
                self._finish(
                    control,
                    TaskState.FAILED,
                    TaskEventKind.FAILED,
                    error=message.message,
                    reject_stopped=True,
                )
            else:
                self._finish(
                    control,
                    TaskState.FAILED,
                    TaskEventKind.FAILED,
                    error=message.message,
                    reject_stopped=True,
                )

    def _request_timeout(self, control: _TaskControl) -> None:
        changed = False
        with self._lock:
            if (
                control.state in TERMINAL_TASK_STATES
                or control.timed_out
                or control.cancel_requested
            ):
                return
            control.timed_out = True
            if control.stop_requested_at is None:
                control.stop_requested_at = time.perf_counter()
            self._apply_event_locked(
                control,
                TaskEventKind.TIMEOUT_REQUESTED,
                TaskState.STOPPING,
                message="计算超过时限，正在停止",
            )
            changed = True
        if changed:
            self._publish_pending()

    def _should_cancel_immediately(self, control: _TaskControl) -> bool:
        with self._lock:
            return control.cancel_requested or control.timed_out

    def _terminal(self, control: _TaskControl) -> bool:
        with self._lock:
            return control.state in TERMINAL_TASK_STATES

    def _transition(
        self,
        control: _TaskControl,
        kind: TaskEventKind,
        state: TaskState,
        *,
        message: str = "",
    ) -> None:
        with self._lock:
            if control.state in TERMINAL_TASK_STATES:
                return
            if kind == TaskEventKind.STARTED and control.state != TaskState.QUEUED:
                return
            self._apply_event_locked(control, kind, state, message=message)
        self._publish_pending()

    def _finish(
        self,
        control: _TaskControl,
        state: TaskState,
        kind: TaskEventKind,
        *,
        message: str = "",
        error: str | None = None,
        solution: object | None = None,
        reject_stopped: bool = False,
    ) -> bool:
        if state not in TERMINAL_TASK_STATES:
            raise ValueError(f"不是任务终态: {state}")
        with self._lock:
            if control.state in TERMINAL_TASK_STATES:
                return False
            if reject_stopped and (
                control.cancel_requested or control.timed_out or control.state is TaskState.STOPPING
            ):
                return False
            if error is not None:
                control.error = error
            if solution is not None:
                control.solution = solution
            self._apply_event_locked(
                control,
                kind,
                state,
                message=message,
            )
            control.terminal_event.set()
        self._publish_pending()
        return True

    def _apply_event_locked(
        self,
        control: _TaskControl,
        kind: TaskEventKind,
        state: TaskState,
        *,
        message: str = "",
    ) -> None:
        control.sequence += 1
        control.state = state
        if state is TaskState.RUNNING and control.started_at is None:
            control.started_at = utc_now()
        if state in TERMINAL_TASK_STATES:
            control.finished_at = utc_now()
        event = TaskEvent(
            task_id=control.task_id,
            run_id=control.run_id,
            sequence=control.sequence,
            kind=kind,
            state=state,
            timestamp=utc_now(),
            message=message,
            solution=control.solution,
        )
        # Publish to the ordered channels while holding the state lock so
        # sequence numbers and delivery order cannot diverge across threads.
        self._history.append(event)
        self._events.put(event)
        self._pending_deliveries.append(
            _EventDelivery(
                event=event,
                listeners=tuple(self._listeners),
                task_listener=control.listener,
            )
        )

    def _publish_pending(self) -> None:
        """Deliver queued events in sequence without holding the state lock."""
        while True:
            with self._lock:
                if self._delivery_active:
                    return
                if not self._pending_deliveries:
                    return
                self._delivery_active = True
                delivery = self._pending_deliveries.popleft()

            while True:
                for listener in delivery.listeners:
                    try:
                        listener(delivery.event)
                    except Exception:
                        # A faulty Qt bridge must not corrupt task state.
                        continue
                if delivery.task_listener is not None:
                    with suppress(Exception):
                        delivery.task_listener(delivery.event)

                with self._lock:
                    if not self._pending_deliveries:
                        self._delivery_active = False
                        return
                    delivery = self._pending_deliveries.popleft()
