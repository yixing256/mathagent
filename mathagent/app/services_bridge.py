"""Qt bridges for isolated solver tasks and background file reads."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from itertools import count
from pathlib import Path
from threading import Event
from typing import TypeVar, cast

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from mathagent.core.contracts import ImportSpec, JsonObject, TaskSnapshot, TaskState
from mathagent.core.lp_types import SolveOptions
from mathagent.services.model_codec import AnySolution, ModelInput
from mathagent.services.model_templates.production import ProductionImport, import_production
from mathagent.services.project_store import ProjectStore
from mathagent.services.solve_service import SolveRequest, build_problem
from mathagent.services.tasks import DEFAULT_TASK_TIMEOUT_SECONDS, TaskManager

_task_counter = count(1)


class SolveBridge(QObject):
    """Run and persist a task before publishing its terminal state to the GUI."""

    resultReady = Signal(str, object)
    failed = Signal(str, str)
    busyChanged = Signal(bool)
    settled = Signal(str, str, str, str)

    def __init__(
        self, parent: QObject | None = None, *, manager: TaskManager | None = None
    ) -> None:
        super().__init__(parent)
        self._manager = manager or TaskManager()
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="save-solve")
        self._current: str | None = None
        self._pending: dict[str, tuple[Future[TaskSnapshot], Event]] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._deliver)
        manager_to_close, writer_to_close = self._manager, self._writer

        def release() -> None:
            manager_to_close.shutdown()
            writer_to_close.shutdown()

        self.destroyed.connect(release)

    @property
    def is_busy(self) -> bool:
        return self._current is not None

    def submit(
        self,
        request: SolveRequest | ModelInput,
        *,
        run_id: str | None = None,
        store: ProjectStore | None = None,
        input_snapshot: JsonObject | None = None,
    ) -> str:
        previous = self._current
        if previous is not None and not self.cancel():
            self._pending[previous][1].set()
        timeout = DEFAULT_TASK_TIMEOUT_SECONDS
        options = None
        model: ModelInput
        if isinstance(request, SolveRequest):
            model = build_problem(request)
            options = SolveOptions(time_limit_seconds=request.time_limit_seconds)
            timeout = request.time_limit_seconds + 5.0
        else:
            model = request
        initial = self._manager.submit(model, options, run_id=run_id, timeout_seconds=timeout)
        task_id = initial.task_id
        superseded = Event()
        self._current = task_id

        def persist() -> TaskSnapshot:
            final = self._manager.wait(task_id)
            if store is not None:
                try:
                    store.save_run(
                        model,
                        cast(AnySolution | None, final.solution),
                        task_id=task_id,
                        run_id=final.run_id,
                        options=options,
                        input_snapshot=input_snapshot,
                        status=final.state,
                        error=final.error,
                        make_current=(
                            final.state is TaskState.SUCCEEDED and not superseded.is_set()
                        ),
                    )
                except Exception as error:
                    return replace(
                        final,
                        run_id="",  # No persisted run to select in project history.
                        state=TaskState.FAILED,
                        solution=None,
                        error=f"保存运行记录失败：{error}",
                    )
            return final

        self._pending[task_id] = (self._writer.submit(persist), superseded)
        self._timer.start()
        self.busyChanged.emit(True)
        return task_id

    def cancel(self) -> bool:
        task_id = self._current
        if task_id is None or not self._manager.cancel(task_id):
            return False
        self._pending[task_id][1].set()
        self._current = None
        self.busyChanged.emit(False)
        return True

    def _deliver(self) -> None:
        for task_id, (future, _) in tuple(self._pending.items()):
            if not future.done() or task_id not in self._pending:
                continue
            final = future.result()
            self._pending.pop(task_id, None)
            if task_id == self._current:
                self._current = None
                self.busyChanged.emit(False)
                if self._current is None:
                    if final.state is TaskState.SUCCEEDED:
                        self.resultReady.emit(task_id, final.solution)
                    elif final.state is not TaskState.CANCELED:
                        self.failed.emit(task_id, final.error or final.state.value)
            self.settled.emit(task_id, final.run_id, final.state.value, final.error or "")
        if not self._pending:
            self._timer.stop()

    def shutdown(self) -> None:
        self.cancel()
        self._timer.stop()
        self._manager.shutdown()
        self._writer.shutdown()
        self._current = None
        self._pending.clear()


_Result = TypeVar("_Result")


class _JobSignals(QObject):
    finished = Signal(object, object, str)


class _WorkbenchJob(QRunnable):
    def __init__(
        self, work: Callable[[Callable[[], bool]], object], stop: Event, signals: _JobSignals
    ) -> None:
        super().__init__()
        self.work, self.stop, self.signals = work, stop, signals

    def run(self) -> None:
        try:
            result = self.work(self.stop.is_set)
        except Exception as exc:
            if not self.stop.is_set():
                self.signals.finished.emit(self.stop, None, str(exc))
        else:
            if not self.stop.is_set():
                self.signals.finished.emit(self.stop, result, "")


class WorkbenchJobs(QObject):
    """Deliver only the current model or project operation to the GUI thread."""

    failed = Signal(str)
    busyChanged = Signal(bool)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._signals = _JobSignals()
        self._signals.finished.connect(self._finish)
        self._stop: Event | None = None
        self._done: Callable[[object], None] | None = None

    @property
    def is_busy(self) -> bool:
        return self._stop is not None

    def start(
        self, work: Callable[[Callable[[], bool]], _Result], done: Callable[[_Result], None]
    ) -> None:
        self.cancel()
        self._stop = Event()
        self._done = lambda result: done(cast(_Result, result))
        self.busyChanged.emit(True)
        QThreadPool.globalInstance().start(_WorkbenchJob(work, self._stop, self._signals))

    def cancel(self) -> bool:
        if self._stop is None:
            return False
        self._stop.set()
        self._stop = self._done = None
        self.busyChanged.emit(False)
        return True

    def _finish(self, stop: Event, result: object, error: str) -> None:
        if stop is not self._stop:
            return
        done = self._done
        self._stop = self._done = None
        self.busyChanged.emit(False)
        if error:
            self.failed.emit(error)
        elif done is not None:
            done(result)


class FileReadSignals(QObject):
    succeeded = Signal(str, object)
    failed = Signal(str, str)


class FileReadRunnable(QRunnable):
    def __init__(
        self,
        task_id: str,
        source: Path | str,
        spec: ImportSpec,
        complete: bool,
        stop: Event,
        signals: FileReadSignals,
    ) -> None:
        super().__init__()
        self.task_id = task_id
        self.source = source
        self.spec = spec
        self.complete = complete
        self.stop = stop
        self.signals = signals

    def run(self) -> None:
        try:
            result = import_production(
                self.source, self.spec, complete=self.complete, canceled=self.stop.is_set
            )
        except Exception as exc:
            if not self.stop.is_set():
                self.signals.failed.emit(self.task_id, str(exc))
        else:
            if not self.stop.is_set():
                self.signals.succeeded.emit(self.task_id, result)


class FileBridge(QObject):
    """只接受最近一次读取，改选文件或映射时停止上一任务。"""

    resultReady = Signal(object)
    failed = Signal(str)
    busyChanged = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._signals = FileReadSignals()
        self._pool = QThreadPool.globalInstance()
        self._stop = Event()
        self._current: str | None = None
        self._signals.succeeded.connect(self._on_result)
        self._signals.failed.connect(self._on_failed)

    def read(self, source: Path | str, spec: ImportSpec, *, complete: bool) -> None:
        self.cancel()
        self._stop = Event()
        self._current = f"F{next(_task_counter):03d}"
        self.busyChanged.emit(True)
        self._pool.start(
            FileReadRunnable(self._current, source, spec, complete, self._stop, self._signals)
        )

    def cancel(self) -> None:
        self._stop.set()
        if self._current is not None:
            self._current = None
            self.busyChanged.emit(False)

    def _on_result(self, task_id: str, result: ProductionImport) -> None:
        if task_id == self._current:
            self._current = None
            self.busyChanged.emit(False)
            self.resultReady.emit(result)

    def _on_failed(self, task_id: str, message: str) -> None:
        if task_id == self._current:
            self._current = None
            self.busyChanged.emit(False)
            self.failed.emit(message)
