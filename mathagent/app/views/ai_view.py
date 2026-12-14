"""解释当前选中的已保存运行。仅在用户确认摘要后启动请求。"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import workspace as W
from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.assistant_panel import RunTrace
from mathagent.app.views.orbit import Contours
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
    thinking = Signal(str)
    completed = Signal(str)

    def __init__(
        self,
        store: ProjectStore,
        record: RunRecord,
        protocol: str,
        model: str,
        preview: str,
        draft: str,
        parent: QWidget,
        connection: Connection | None = None,
    ) -> None:
        super().__init__(parent)
        self.store, self.record = store, record
        self.protocol, self.model, self.preview = protocol, model, preview
        self.connection = connection
        self.draft = draft

    def run(self) -> None:
        try:
            client = (
                provider_client(self.connection)
                if self.connection
                else build_client(self.protocol, self.model or None, store=KeyringStore())
            )
            service = ExplainService(client)
            request = replace(
                service.build_request(
                    run_from_record(self.record),
                    max_tokens=int(client.profile.defaults.get("max_tokens", 8192))
                    if client.profile.models
                    else 8192,
                    temperature=None,
                ),
                prefer_thinking=True,
            )
            if request.messages[0].text != self.preview:
                self.completed.emit(T.AI_PREVIEW_CHANGED)
                return
            # Compare the original snapshot, then send exactly the confirmed draft.
            request = replace(request, messages=(replace(request.messages[0], text=self.draft),))
            result = service.explain_saved_run(
                self.store,
                self.record.run_id,
                request,
                self.isInterruptionRequested,
                self.delta.emit,
                self.thinking.emit,
            )
            self.completed.emit(result.user_message or T.AI_SAVED)
        except Exception as error:
            self.completed.emit(getattr(error, "user_message", "解读失败，请检查供应商和模型设置"))


class AiView(QWidget):
    stopped = Signal()
    historyRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store: ProjectStore | None = None
        self._record: RunRecord | None = None
        self._worker: _ExplainThread | None = None
        self.connection: Connection | None = None
        self._original = ""
        self._drafts: dict[str, str] = {}
        self._before_restore: str | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card, layout = make_card(T.AI_TITLE, W.DRAFT_HINT)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        head = QHBoxLayout()
        self._context = QLabel()
        self._context.setObjectName("sheetMeta")
        head.addWidget(self._context, 1)
        self.compare = QPushButton("对照原摘要")
        self.compare.setObjectName("sheetMode")
        self.compare.setCheckable(True)
        self.compare.setToolTip("显示原始计算摘要，方便对照修改。仅发送下方输入框里的内容。")
        head.addWidget(self.compare)
        self.history = QPushButton("运行记录")
        self.history.setObjectName("taskAction")
        self.history.clicked.connect(self.historyRequested.emit)
        self.history.hide()
        head.addWidget(self.history)
        layout.addLayout(head)
        self.reference = QPlainTextEdit()
        self.reference.setReadOnly(True)
        self.reference.setObjectName("summaryReference")
        self.reference.setAccessibleName("计算摘要，仅供对照")
        self.reference.setFixedHeight(68)
        self.reference.hide()
        self.compare.toggled.connect(self.reference.setVisible)
        layout.addWidget(self.reference)
        self._empty = Contours()
        layout.addWidget(self._empty, 1)
        self._answer = QPlainTextEdit()
        self._answer.setReadOnly(True)
        self._answer.setObjectName("resultAnswer")
        self._answer.setAccessibleName(T.AI_TITLE)
        self._answer.setPlaceholderText(W.DRAFT_REPLY)
        layout.addWidget(self._answer, 3)
        self.trace = RunTrace()
        layout.addWidget(self.trace)
        self._summary = QPlainTextEdit()
        self._summary.setObjectName("messageComposer")
        self._summary.setAccessibleName(W.DRAFT_CONTEXT)
        self._summary.setPlaceholderText(W.DRAFT_PLACEHOLDER)
        self._summary.setMinimumHeight(94)
        self._protocol = QComboBox()
        self._protocol.addItem("OpenAI Compatible", "openai")
        self._protocol.addItem("Anthropic Compatible", "anthropic")
        self._model = QLineEdit()
        self._model.setPlaceholderText(T.AI_MODEL_HINT)
        options = QHBoxLayout()
        options.addWidget(self._protocol)
        options.addWidget(self._model)
        layout.addLayout(options)
        self._prompts = QWidget()
        prompts = QHBoxLayout(self._prompts)
        prompts.setContentsMargins(0, 0, 0, 0)
        for question in W.QUESTIONS:
            button = QPushButton(question)
            button.setObjectName("taskAction")
            button.setToolTip("添加到待发消息，可继续编辑")
            button.clicked.connect(lambda checked=False, q=question: self._append_question(q))
            prompts.addWidget(button)
        prompts.addStretch()
        layout.addWidget(self._prompts)
        layout.addWidget(self._summary, 2)
        actions = QHBoxLayout()
        self._copy = QPushButton(W.DRAFT_COPY)
        self._copy.clicked.connect(
            lambda: QApplication.clipboard().setText(self._summary.toPlainText())
        )
        self._restore = QPushButton(W.DRAFT_RESTORE)
        self._restore.clicked.connect(self._reset_draft)
        self._send = QPushButton(W.DRAFT_SEND)
        self._send.setObjectName("focalAction")
        self._send.clicked.connect(self._start)
        self._stop = QPushButton(T.TOOLBAR_CANCEL)
        self._stop.clicked.connect(self.stop)
        self._stop.hide()
        self._feedback = QLabel()
        self._feedback.setWordWrap(True)
        self._feedback.setTextFormat(Qt.TextFormat.PlainText)
        self._feedback.setObjectName("sheetMeta")
        actions.addWidget(self._restore)
        actions.addWidget(self._copy)
        actions.addWidget(self._feedback, 1)
        actions.addWidget(self._stop)
        actions.addWidget(self._send)
        layout.addLayout(actions)
        root.addWidget(card)
        self._summary.textChanged.connect(self._edited)
        self.select_run(None, None)

    def heightForWidth(self, width: int) -> int:
        # Reply and draft have independent scrollbars. Keep Send on screen.
        return self.minimumSizeHint().height()

    def _append_question(self, question: str) -> None:
        self._summary.appendPlainText(question)
        self._summary.moveCursor(QTextCursor.MoveOperation.End)
        self._summary.setFocus()

    def _edited(self) -> None:
        self._before_restore = None
        self._refresh()

    def _reset_draft(self) -> None:
        old = self._before_restore
        current = self._summary.toPlainText()
        self._summary.setPlainText(self._original if old is None else old)
        self._before_restore = current if old is None else None
        self._refresh()
        self._summary.setFocus()

    def _refresh(self) -> None:
        ready = self._record is not None and self._store is not None
        text = self._summary.toPlainText()
        self._copy.setEnabled(ready and bool(text.strip()))
        self._restore.setText(W.DRAFT_RESTORE if self._before_restore is None else W.DRAFT_UNDO)
        self._restore.setEnabled(
            ready and (text != self._original or self._before_restore is not None)
        )
        self._send.setEnabled(ready and self._worker is None and bool(text.strip()))

    def select_run(
        self, store: ProjectStore | None, record: RunRecord | None, summary: str = ""
    ) -> None:
        if store is not self._store:
            self._drafts.clear()
        elif self._record is not None:
            draft = self._summary.toPlainText()
            if draft != self._original:
                self._drafts[self._record.run_id] = draft
            else:
                self._drafts.pop(self._record.run_id, None)
        self._store, self._record = store, record
        self.trace.clear()
        self._original = summary if record else ""
        self.compare.setChecked(False)
        self.compare.setVisible(record is not None)
        self.reference.setPlainText(self._original)
        self._before_restore = None
        self._context.setText(
            f"{record.created_at[:19].replace('T', ' ')}    ·    {record.run_id}"
            if record
            else W.DRAFT_EMPTY
        )
        self._empty.setVisible(record is None)
        for part in (
            self._answer,
            self._summary,
            self._restore,
            self._copy,
            self._send,
            self._prompts,
        ):
            part.setVisible(record is not None)
        self._summary.setReadOnly(record is None)
        self._summary.setPlaceholderText(W.DRAFT_PLACEHOLDER if record else W.DRAFT_EMPTY)
        self._summary.setPlainText(self._drafts.get(record.run_id, summary) if record else "")
        previous = record.explanations[-1] if record and record.explanations else {}
        self._answer.setPlainText(str(previous.get("text") or ""))
        self._feedback.setText(str(previous.get("error") or (T.AI_DISCLAIMER if record else "")))
        self._refresh()

    def _start(self) -> None:
        if (
            not self._send.isEnabled()
            or self._worker is not None
            or self._store is None
            or self._record is None
        ):
            return
        worker = _ExplainThread(
            self._store,
            self._record,
            str(self._protocol.currentData()),
            self._model.text().strip(),
            self._original,
            self._summary.toPlainText(),
            self,
            self.connection,
        )
        self._worker = worker
        self._answer.clear()
        self._send.setEnabled(False)
        self._stop.setEnabled(True)
        self._stop.show()
        self._feedback.setText(W.DRAFT_BUSY)
        worker.delta.connect(self._receive)
        self.trace.begin(W.DRAFT_BUSY)
        worker.thinking.connect(self._thinking)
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

    def _thinking(self, text: str) -> None:
        if self._showing_worker():
            self.trace.receive(self.trace.ticket, "", text)

    def _receive(self, text: str) -> None:
        if self._showing_worker():
            if self._answer.document().isEmpty():
                self.trace.receive(self.trace.ticket, "正在接收解读", "")
            cursor = QTextCursor(self._answer.document())
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(text)
            if not self._answer.textCursor().hasSelection():
                self._answer.setTextCursor(cursor)

    def _completed(self, message: str) -> None:
        if self._showing_worker():
            self.trace.finish(message)
            self._feedback.setText(message)

    def _finished(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
        self._worker = None
        self._stop.setEnabled(False)
        self._stop.hide()
        self._refresh()
        self.stopped.emit()

    def stop(self) -> bool:
        if self._worker is None or not self._worker.isRunning():
            return False
        self._worker.requestInterruption()
        self._stop.setEnabled(False)
        return True
