"""解释当前选中的已保存运行。仅在用户确认摘要后启动请求。"""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import make_card
from mathagent.core.contracts import RunRecord
from mathagent.services.api import (
    ExplainService,
    KeyringStore,
    build_client,
    run_from_record,
)
from mathagent.services.project_store import ProjectStore
from mathagent.services.providers import Connection, provider_client


class _ExplainThread(QThread):
    delta = Signal(str)
    completed = Signal(str)

    def __init__(
        self,
        store: ProjectStore,
        record: RunRecord,
        protocol: str,
        model: str,
        preview: str,
        parent: QWidget,
        connection: Connection | None = None,
    ) -> None:
        super().__init__(parent)
        self.store, self.record = store, record
        self.protocol, self.model, self.preview = protocol, model, preview
        self.connection = connection

    def run(self) -> None:
        try:
            client = (
                provider_client(self.connection)
                if self.connection
                else build_client(self.protocol, self.model or None, store=KeyringStore())
            )
            service = ExplainService(client)
            request = service.build_request(run_from_record(self.record))
            if request.messages[0].text != self.preview:
                self.completed.emit(T.AI_PREVIEW_CHANGED)
                return
            result = service.explain_saved_run(
                self.store,
                self.record.run_id,
                request,
                self.isInterruptionRequested,
                self.delta.emit,
            )
            self.completed.emit(result.user_message or T.AI_SAVED)
        except Exception as error:
            self.completed.emit(getattr(error, "user_message", "解读失败，请检查供应商和模型设置"))


class AiView(QWidget):
    stopped = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store: ProjectStore | None = None
        self._record: RunRecord | None = None
        self._worker: _ExplainThread | None = None
        self.connection: Connection | None = None
        root = QVBoxLayout(self)
        card, layout = make_card(T.AI_TITLE, T.AI_HINT)
        self._summary = QPlainTextEdit()
        self._summary.setReadOnly(True)
        self._summary.setPlainText(T.AI_NO_RESULT)
        layout.addWidget(QLabel(T.AI_SUMMARY_TITLE))
        layout.addWidget(self._summary)
        self._protocol = QComboBox()
        self._protocol.addItem("OpenAI Compatible", "openai")
        self._protocol.addItem("Anthropic Compatible", "anthropic")
        self._model = QLineEdit()
        self._model.setPlaceholderText(T.AI_MODEL_HINT)
        options = QHBoxLayout()
        options.addWidget(self._protocol)
        options.addWidget(self._model)
        layout.addLayout(options)
        actions = QHBoxLayout()
        copy = QPushButton(T.AI_COPY)
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self._summary.toPlainText()))
        self._send = QPushButton(T.AI_SEND)
        self._send.clicked.connect(self._start)
        self._send.setEnabled(False)
        self._stop = QPushButton(T.TOOLBAR_CANCEL)
        self._stop.clicked.connect(self.stop)
        self._stop.setEnabled(False)
        for button in (copy, self._send, self._stop):
            actions.addWidget(button)
        layout.addLayout(actions)
        self._answer = QPlainTextEdit()
        self._answer.setReadOnly(True)
        layout.addWidget(self._answer)
        self._feedback = QLabel(T.AI_DISCLAIMER)
        self._feedback.setWordWrap(True)
        layout.addWidget(self._feedback)
        root.addWidget(card)

    def select_run(
        self, store: ProjectStore | None, record: RunRecord | None, summary: str = ""
    ) -> None:
        self._store, self._record = store, record
        self._summary.setPlainText(summary if record else T.AI_NO_RESULT)
        previous = record.explanations[-1] if record and record.explanations else {}
        self._answer.setPlainText(str(previous.get("text") or ""))
        self._feedback.setText(str(previous.get("error") or T.AI_DISCLAIMER))
        self._send.setEnabled(record is not None and self._worker is None)

    def _start(self) -> None:
        if self._worker is not None or self._store is None or self._record is None:
            return
        worker = _ExplainThread(
            self._store,
            self._record,
            str(self._protocol.currentData()),
            self._model.text().strip(),
            self._summary.toPlainText(),
            self,
            self.connection,
        )
        self._worker = worker
        self._answer.clear()
        self._send.setEnabled(False)
        self._stop.setEnabled(True)
        worker.delta.connect(self._receive)
        worker.completed.connect(self._completed)
        worker.finished.connect(self._finished)
        worker.start()

    def _showing_worker(self) -> bool:
        return (
            self._worker is not None
            and self._record is not None
            and self._record.run_id == self._worker.record.run_id
            and self._store is self._worker.store
        )

    def _receive(self, text: str) -> None:
        if self._showing_worker():
            self._answer.insertPlainText(text)

    def _completed(self, message: str) -> None:
        if self._showing_worker():
            self._feedback.setText(message)

    def _finished(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
        self._worker = None
        self._stop.setEnabled(False)
        self._send.setEnabled(self._record is not None)
        self.stopped.emit()

    def stop(self) -> bool:
        if self._worker is None or not self._worker.isRunning():
            return False
        self._worker.requestInterruption()
        self._stop.setEnabled(False)
        return True
