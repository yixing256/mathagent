"""Qt 桥接：把 services 的同步求解接成信号，计算永不进 GUI 线程。

依据 00-base.md §6 / 10-role-ui.md §3 / 联调手册 A2：
- QThreadPool + QRunnable 承载，结果用 Signal 回主线程；
- 任务可取消；取消后旧结果晚到不覆盖新状态（以 task_id 裁决）；
- UI 只接状态与结果引用，不直接读 solvers。
"""

from __future__ import annotations

from itertools import count
from pathlib import Path

from PySide6.QtCore import QMutex, QObject, QRunnable, QThreadPool, Signal

from mathagent.services.solve_service import SolveRequest, run_solve

_task_counter = count(1)


class SolveSignals(QObject):
    """QRunnable 不是 QObject，信号必须挂在独立对象上。"""

    started = Signal(str)
    succeeded = Signal(str, object)
    failed = Signal(str, str)
    settled = Signal(str)


class SolveRunnable(QRunnable):
    """可取消的求解任务；工作线程内只碰纯数据，绝不碰 QWidget。"""

    def __init__(self, task_id: str, request: SolveRequest, signals: SolveSignals) -> None:
        super().__init__()
        self._task_id = task_id
        self._request = request
        self._signals = signals
        self._mutex = QMutex()
        self._cancelled = False
        self.setAutoDelete(True)

    def cancel(self) -> None:
        self._mutex.lock()
        try:
            self._cancelled = True
        finally:
            self._mutex.unlock()

    def _is_cancelled(self) -> bool:
        self._mutex.lock()
        try:
            return self._cancelled
        finally:
            self._mutex.unlock()

    def run(self) -> None:
        if self._is_cancelled():
            return
        self._signals.started.emit(self._task_id)
        try:
            solution = run_solve(self._request)
        except Exception as exc:  # noqa: BLE001 - 转成可读失败原因交给 UI
            if not self._is_cancelled():
                self._signals.failed.emit(self._task_id, str(exc))
        else:
            if not self._is_cancelled():
                self._signals.succeeded.emit(self._task_id, solution)
        finally:
            self._signals.settled.emit(self._task_id)


class SolveBridge(QObject):
    """维护当前 task_id；迟到结果直接丢弃，保证「取消后旧结果不覆盖新记录」。"""

    resultReady = Signal(str, object)
    failed = Signal(str, str)
    busyChanged = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._signals = SolveSignals(self)
        self._runnables: dict[str, SolveRunnable] = {}
        self._current: str | None = None
        self._pool = QThreadPool.globalInstance()
        self._signals.started.connect(self._on_started)
        self._signals.succeeded.connect(self._on_succeeded)
        self._signals.failed.connect(self._on_failed)
        self._signals.settled.connect(self._on_settled)

    @property
    def is_busy(self) -> bool:
        return self._current is not None

    def submit(self, request: SolveRequest) -> str:
        task_id = f"T{next(_task_counter):03d}"
        runnable = SolveRunnable(task_id, request, self._signals)
        self._runnables[task_id] = runnable
        self._current = task_id
        self.busyChanged.emit(True)
        self._pool.start(runnable)
        return task_id

    def cancel(self) -> None:
        for runnable in self._runnables.values():
            runnable.cancel()
        self._current = None
        self.busyChanged.emit(False)

    def _on_started(self, task_id: str) -> None:
        if task_id == self._current:
            self.busyChanged.emit(True)

    def _on_succeeded(self, task_id: str, solution: object) -> None:
        if task_id != self._current:
            return
        self.resultReady.emit(task_id, solution)

    def _on_failed(self, task_id: str, message: str) -> None:
        if task_id != self._current:
            return
        self.failed.emit(task_id, message)

    def _on_settled(self, task_id: str) -> None:
        self._runnables.pop(task_id, None)
        if task_id == self._current:
            self._current = None
            self.busyChanged.emit(False)


class FileReadSignals(QObject):
    """文件读取结果信号；文本只在主线程进入控件。"""

    succeeded = Signal(str, str)
    failed = Signal(str, str)


class FileReadRunnable(QRunnable):
    """工作线程内读文件；显式 encoding，Windows 中文路径不依赖系统默认 GBK。"""

    def __init__(self, task_id: str, path: Path, encoding: str, signals: FileReadSignals) -> None:
        super().__init__()
        self._task_id = task_id
        self._path = path
        self._encoding = encoding
        self._signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            text = self._path.read_text(encoding=self._encoding, errors="replace")
        except OSError as exc:
            self._signals.failed.emit(self._task_id, str(exc))
        else:
            self._signals.succeeded.emit(self._task_id, text)


class FileBridge(QObject):
    """CSV 文件读取桥：GUI 线程只发请求与接收文本（00-base.md §6）。"""

    textReady = Signal(str)
    failed = Signal(str)
    busyChanged = Signal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._signals = FileReadSignals(self)
        self._pool = QThreadPool.globalInstance()
        self._signals.succeeded.connect(self._on_text)
        self._signals.failed.connect(self._on_failed)

    @staticmethod
    def _next_id() -> str:
        return f"F{next(_task_counter):03d}"

    def read(self, path: Path, encoding: str = "utf-8") -> str:
        task_id = self._next_id()
        self.busyChanged.emit(True)
        self._pool.start(FileReadRunnable(task_id, path, encoding, self._signals))
        return task_id

    def _on_text(self, task_id: str, text: str) -> None:
        self.busyChanged.emit(False)
        self.textReady.emit(text)

    def _on_failed(self, task_id: str, message: str) -> None:
        self.busyChanged.emit(False)
        self.failed.emit(message)
