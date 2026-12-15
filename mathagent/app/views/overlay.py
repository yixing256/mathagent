"""Non-modal scoped assistant, with independent private history for both work flows."""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QSettings,
    QSignalBlocker,
    QStandardPaths,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QKeyEvent, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.core.book import Draft, family
from mathagent.core.contracts import RunRecord
from mathagent.services.chats import Chats, Thread, clean
from mathagent.services.project_file import ProjectFile
from mathagent.services.providers import provider_client
from mathagent.services.review_mcp import ReviewServer, answer, available
from mathagent.services.trials import Trials, revision
from mathagent.viz.time_response import TimeResponseChart

if TYPE_CHECKING:
    from mathagent.app.workspace_window import WorkspaceWindow


class Archive(QDialog):
    def __init__(self, owner: Assistant, studio: bool) -> None:
        super().__init__(owner.w)
        self.owner = owner
        self.db = owner.db
        self.studio = studio
        self.scope = owner.conversation(studio).scope
        self.setWindowTitle(("建模助手" if studio else "分析助手") + " · 本机对话")
        self.resize(690, 430)
        root = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索标题或对话内容")
        root.addWidget(self.search)
        row = QHBoxLayout()
        self.listing = QListWidget()
        self.viewer = QTextBrowser()
        self.viewer.setOpenLinks(False)
        row.addWidget(self.listing, 2)
        row.addWidget(self.viewer, 3)
        root.addLayout(row)
        actions = QHBoxLayout()
        root.addLayout(actions)
        for name, fn in [
            ("继续对话", self.resume),
            ("改名", self.rename),
            ("导出所选…", self.export),
            ("删除…", self.remove),
        ]:
            button = QPushButton(name)
            button.clicked.connect(fn)
            actions.addWidget(button)
        self.item: Thread | None = None
        self.search.textChanged.connect(self.refresh)
        self.listing.currentRowChanged.connect(self.select)
        self.refresh()

    def refresh(self) -> None:
        self.listing.clear()
        self.items = self.db.listing(self.scope, self.search.text())
        for _, title, date in self.items:
            self.listing.addItem(title + "\n" + date[:16])
        self.listing.setCurrentRow(0)
        if not self.items:
            self.viewer.setPlainText("当前模型暂无匹配的本机对话。")

    def select(self, i: int) -> None:
        self.item = None
        if i >= 0:
            self.item = self.db.load(self.scope, self.items[i][0])
            self.viewer.setPlainText(transcript(self.item))

    def resume(self) -> None:
        if self.item and self.owner.conversation(self.studio).scope == self.item.scope:
            self.owner.resume(self.item, self.studio)
            self.accept()

    def rename(self) -> None:
        if self.item:
            name, ok = QInputDialog.getText(self, "重命名", "对话标题", text=self.item.title)
            if ok and clean(name):
                self.item.title = clean(name)[:80]
                self.db.save(self.item)
                current = self.owner.conversation(self.studio)
                if self.item.key == current.key:
                    current.title = self.item.title
                self.refresh()

    def export(self) -> None:
        if self.item:
            name = QFileDialog.getSaveFileName(self, "仅导出本次对话", "对话.txt", "文本 (*.txt)")[
                0
            ]
            if name:
                try:
                    self.item.export(Path(name))
                except (OSError, ValueError) as error:
                    QMessageBox.warning(self, "导出失败", str(error))

    def remove(self) -> None:
        if (
            self.item
            and QMessageBox.question(self, "删除本机对话", "删除所选对话？此操作无法撤销。")
            == QMessageBox.StandardButton.Yes
        ):
            self.db.delete(self.scope, self.item.key)
            if self.owner.conversation(self.studio).key == self.item.key:
                self.owner.resume(Thread(self.scope), self.studio)
            self.refresh()


def transcript(thread: Thread) -> str:
    return "\n\n".join(f"{role}\n{text}" for role, text in thread.messages)


class Assistant(QObject):
    progress = Signal(object, str)

    def __init__(self, w: WorkspaceWindow) -> None:
        super().__init__(w)
        self.w = w
        root = Path(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        )
        if w._settings.format() == QSettings.Format.IniFormat:
            root = Path(w._settings.fileName()).parent
        self.db = Chats(root / "private" / "conversations.sqlite")
        self.local = uuid4().hex
        self.project = self.local
        self.builder = Thread(("studio", self.local, ""))
        self.chat = Thread(("review", self.local, ""))
        self.job = WorkbenchJobs(self)
        self.job.failed.connect(self.error)
        self.job.busyChanged.connect(self.busy)
        self.checkpoint: object = None
        self.progress.connect(self.step)
        self.candidate: Trials | None = None
        self.parent_widget = w.centralWidget()
        self.ball = QPushButton("✦", self.parent_widget)
        self.ball.setObjectName("reviewBall")
        self.ball.setFixedSize(44, 44)
        self.ball.setToolTip("AI 分析助手   ·   可拖动   Alt+J")
        self.ball.setAccessibleName("AI 分析助手")
        self.ball.clicked.connect(self.toggle)
        self.panel = QFrame(self.parent_widget)
        self.panel.setObjectName("reviewGlass")
        self.panel.hide()
        self.ball.hide()
        rootbox = QVBoxLayout(self.panel)
        rootbox.setContentsMargins(13, 9, 13, 12)
        head = QHBoxLayout()
        self.title = QLabel("✦   分析助手")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setCursor(Qt.CursorShape.SizeAllCursor)
        head.addWidget(self.title, 1)
        self.past = QPushButton("历史")
        self.past.clicked.connect(lambda: self.history(False))
        self.new = QPushButton("新对话")
        self.new.clicked.connect(self.fresh)
        close = QPushButton("−")
        close.setToolTip("收起   Esc")
        close.clicked.connect(self.toggle)
        for button in (self.past, self.new, close):
            head.addWidget(button)
        rootbox.addLayout(head)
        self.context = QLabel()
        self.context.setMinimumWidth(0)
        self.context.setTextFormat(Qt.TextFormat.PlainText)
        rootbox.addWidget(self.context)
        self.text = QTextBrowser()
        self.text.setOpenLinks(False)
        self.text.setObjectName("reviewTranscript")
        self.text.setMinimumHeight(58)
        rootbox.addWidget(self.text, 1)
        self.chart = TimeResponseChart()
        self.chart.setMinimumSize(240, 222)
        self.chart.setMaximumHeight(222)
        self.chart.hide()
        rootbox.addWidget(self.chart)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setMaximumHeight(62)
        rootbox.addWidget(self.notice)
        bar = QHBoxLayout()
        self.tune = QPushButton("本机试调 PID")
        self.tune.clicked.connect(self.local_tune)
        self.apply = QPushButton("确认应用并运行")
        self.apply.clicked.connect(self.accept)
        self.discard = QPushButton("放弃")
        self.discard.clicked.connect(self.reject)
        for button in (self.tune, self.apply, self.discard):
            bar.addWidget(button)
        bar.addStretch()
        rootbox.addLayout(bar)
        self.input = QPlainTextEdit()
        self.input.setFixedHeight(65)
        self.input.setPlaceholderText("提问或描述目标    Enter 发送 · Shift+Enter 换行")
        rootbox.addWidget(self.input)
        footer = QHBoxLayout()
        self.model = QPushButton()
        self.model.setMenu(w._picker)
        self.send = QPushButton("发送  ↗")
        self.send.setObjectName("reviewSend")
        self.send.clicked.connect(self.submit)
        self.stop = QPushButton("停止")
        self.stop.clicked.connect(self.cancel)
        self.stop.hide()
        footer.addWidget(self.model)
        footer.addStretch()
        footer.addWidget(self.stop)
        footer.addWidget(self.send)
        rootbox.addLayout(footer)
        self.anchor: QPoint | None = None
        self.moving = False
        self.dragged_panel = w._settings.contains("review/panel")
        self.offset = QPoint()
        self.enabled = False
        self.expanded = False
        self.focus_model: Draft | None = None
        self.run = ""
        self.screen = ""
        self.reject()
        self.parent_widget.installEventFilter(self)
        for obj in (self.ball, self.title, self.input):
            obj.installEventFilter(self)
        QShortcut(QKeySequence("Alt+J"), w).activated.connect(self.toggle)
        esc = QShortcut(QKeySequence("Escape"), self.panel)
        esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        esc.activated.connect(self.toggle)
        w._studio.past_chat.clicked.connect(lambda: self.history(True))
        w._studio.messageAdded.connect(self.remember)
        w._studio.chatReset.connect(self.reset_builder)
        w._dynamics.changed.connect(self.invalidate)
        w._studio.editor.textChanged.connect(self.invalidate)
        w._model_view.modelChanged.connect(self.invalidate)
        self.last_key = ""
        w.docs.picker.currentIndexChanged.connect(lambda: QTimer.singleShot(0, self.sync))
        self.place()
        self.sync()

    def conversation(self, studio: bool) -> Thread:
        return self.builder if studio else self.chat

    def reset_builder(self) -> None:
        self.builder = Thread(("studio", self.project, self.w.docs.book.active))

    def rebind(self, project: str) -> None:
        if self.project != self.local or project == self.local:
            return
        try:
            self.db.rebind(self.local, project)
        except Exception:
            self.w._status_message("本机对话关联失败，请检查存储位置和可用空间")
        self.project = project
        for item in (self.builder, self.chat):
            assistant, _, model = item.scope
            item.scope = (assistant, project, model)
            self.store(item)

    def remember(self, role: str, text: str) -> None:
        self.builder.add(role, text)
        # A successful generation may create a different model. Wait for its ID.
        if self.builder.scope[2] and role == "我" and self.w._studio._ai_pending:
            return
        self.store(self.builder)

    def store(self, item: Thread) -> None:
        try:
            self.db.save(item)
        except Exception:
            self.w._status_message("本机对话保存失败，请检查存储位置和可用空间")

    def resume(self, item: Thread, studio: bool) -> None:
        if studio:
            view = self.w._studio
            with QSignalBlocker(view):
                view._clear_chat()
                for role, text in item.messages:
                    view._message(role, text)
                    if role == "我":
                        view.remember_question(text)
                prompts = [
                    text
                    for role, text in item.messages
                    if (role == "我" and text != "更新参数表")
                    or (role == "建模助手" and text.startswith("请补充或调整条件"))
                ]
                if prompts:
                    view._followup = "\n".join(prompts)[-2000:] + "\n用户补充："
            self.builder = item
        else:
            self.reject()
            self.chat = item
            self.input.clear()
            self.render()

    def history(self, studio: bool) -> None:
        Archive(self, studio).exec()

    def fresh(self) -> None:
        self.resume(Thread(self.chat.scope), False)

    def render(self) -> None:
        self.text.setPlainText(
            transcript(self.chat)
            or "可以问我参数含义、异常原因，或给出调参目标。\n\n"
            "模型按需请求数据，试算不会改动草稿。"
        )
        bar = self.text.verticalScrollBar()
        bar.setValue(bar.maximum())

    def note(self, sender: str, text: str) -> None:
        self.chat.add(sender, text)
        self.store(self.chat)
        self.render()

    def sync(self) -> None:
        w = self.w
        if w.docs.muted:
            return
        store = w._store
        project = store.identity if isinstance(store, ProjectFile) else self.local
        key = w.docs.book.active
        if project != self.project or key != self.last_key:
            if project == self.project and (w._studio._ai_pending or w._studio.solving_proposal):
                if self.builder.scope[2] and self.builder.scope[2] != key:
                    self.builder = Thread(
                        ("studio", project, key),
                        title=self.builder.title,
                        messages=self.builder.messages.copy(),
                    )
                else:
                    self.builder.scope = ("studio", project, key)
                self.store(self.builder)
            else:
                self.resume(Thread(("studio", project, key)), True)
            self.last_key = key
            self.project = project
        pane = w._vm.pane
        labels = {
            "model": "线性表格",
            "dynamics": "动态仿真",
            "import": "数据工作区",
            "run": "运行记录",
            "compare": "运行对比",
        }
        self.enabled = pane in labels
        self.title.setText("✦   AI 助手  ·  " + labels.get(pane, ""))
        m = w.docs.book.current
        rid = ""
        if pane == "run":
            record = w._results_view.selected_record
            rid = record.run_id if record else ""
            owner = (record.input_snapshot or {}).get("model_id") if record else ""
            m = next((x for x in w.docs.book.models if x.key == owner), None)
        if pane == "compare":
            rid = str(w.compare.b.currentData() or "")
            m = next(
                (x for x in w.docs.book.models if x.key == w.compare.owner.currentData()), None
            )
        if (
            m
            and pane in ("model", "dynamics")
            and family(m.source) != {"model": "linear", "dynamics": "dynamic"}[pane]
        ):
            m = None
        scope = ("review", project, m.key if m else "")
        if scope != self.chat.scope or rid != self.run or pane != self.screen:
            self.cancel()
            self.reject()
            if scope != self.chat.scope:
                self.resume(Thread(scope), False)
            self.expanded = False
        self.focus_model = m
        self.screen = pane
        self.run = rid
        self.invalidate()
        suffix = f"   ·   修订 {m.revision}" if m else ""
        if rid:
            suffix += "   ·   历史只读"
        metrics = self.context.fontMetrics()
        name = m.name if m else "未选择数学模型"
        self.context.setToolTip(name + suffix)
        self.context.setText(
            metrics.elidedText(
                name, Qt.TextElideMode.ElideRight, 345 - metrics.horizontalAdvance(suffix)
            )
            + suffix
        )
        connection = w._studio.connection
        model_name = connection.model or connection.profile.default_model or "选择模型"
        self.model.setText(
            self.model.fontMetrics().elidedText(model_name, Qt.TextElideMode.ElideRight, 195)
        )
        self.model.setToolTip(connection.label + " · " + model_name)
        if not self.job.is_busy and not self.candidate:
            self.notice.setText(
                "可按需读取当前模型  ·  写入前需确认"
                if m and available(connection)
                else "仅普通问答。可在模型管理中检测工具调用。"
                if m
                else "请先选择数学模型。"
            )
        self.tune.setVisible(
            bool(m and family(m.source) == "dynamic" and not rid and not self.candidate)
        )
        self.ball.setVisible(self.enabled and not self.expanded)
        self.panel.setVisible(self.enabled and self.expanded)
        self.place()

    def toggle(self) -> None:
        if not self.enabled:
            return
        self.expanded = not self.expanded
        self.sync()
        if self.expanded:
            self.input.setFocus()

    def place(self) -> None:
        width, height = self.parent_widget.width(), self.parent_widget.height()
        self.panel.resize(min(380, width - 24), min(482 if self.candidate else 405, height - 66))
        for widget, key in ((self.ball, "ball"), (self.panel, "panel")):
            x = width - widget.width() - 22
            # The run footer has room below the final time tick. Other pages
            # keep their bottom action rows clear. A dragged position wins.
            above_actions = key == "ball" and self.screen != "run"
            y = height - widget.height() - (76 if above_actions else 16)
            saved = self.w._settings.value("review/" + key, QPoint(x, y))
            if not isinstance(saved, QPoint):
                saved = QPoint(x, y)
            if (
                widget is self.panel
                and not self.dragged_panel
                and self.w._settings.contains("review/ball")
            ):
                saved = QPoint(
                    self.ball.x() - self.panel.width() + 44,
                    self.ball.y() - self.panel.height() + 44,
                )
            widget.move(
                max(8, min(x + 14, saved.x())),
                max(54, min(height - widget.height() - 8, saved.y())),
            )
            widget.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parent_widget and event.type() == QEvent.Type.Resize:
            self.place()
        if (
            watched is self.input
            and isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.submit()
            return True
        if (watched is self.ball or watched is self.title) and isinstance(event, QMouseEvent):
            widget = self.ball if watched is self.ball else self.panel
            pos = event.globalPosition().toPoint()
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self.anchor = pos
                self.offset = pos - widget.pos()
                self.moving = False
            if self.anchor is not None and event.type() == QEvent.Type.MouseMove:
                if (pos - self.anchor).manhattanLength() > 5:
                    self.moving = True
                if self.moving:
                    self.dragged_panel = widget is self.panel
                    if widget is self.ball:
                        self.w._settings.remove("review/panel")
                    self.w._settings.setValue(
                        "review/" + ("ball" if widget is self.ball else "panel"), pos - self.offset
                    )
                    self.place()
                    return True
            if event.type() == QEvent.Type.MouseButtonRelease:
                self.anchor = None
                if self.moving:
                    self.ball.setDown(False)
                    self.moving = False
                    return True
        return super().eventFilter(watched, event)

    def busy(self, busy: bool) -> None:
        for item in (self.input, self.past, self.new, self.tune, self.model):
            item.setEnabled(not busy)
        self.send.setVisible(not busy and not self.candidate)
        self.stop.setVisible(busy)

    def cancel(self) -> None:
        if self.job.cancel():
            self.notice.setText("已停止，草稿未更改")
        self.checkpoint = None

    def error(self, message: str) -> None:
        self.note("提示", message)
        self.notice.setText("任务未完成，草稿未更改")

    def step(self, ticket: object, text: str) -> None:
        if self.checkpoint is ticket and self.job.is_busy:
            self.notice.setText(text)

    def local_tune(self) -> None:
        value, ok = QInputDialog.getDouble(
            self.panel, "本机 PID 试算", "超调目标上限（%）", 5, 0, 100, 2
        )
        if ok:
            self.start(f"本机试算：超调不超过 {value:g}%", value)

    def submit(self) -> None:
        text = self.input.toPlainText().strip()
        if text and not self.job.is_busy:
            self.input.clear()
            self.start(text, None)

    def start(self, text: str, limit: float | None) -> None:
        self.sync()
        self.reject()
        w = self.w
        if self.focus_model and not self.run and not w.docs.can_trial():
            self.notice.setText(
                "请先修正未完成的参数。" if w.docs.incomplete else "请等待当前运行或保存完成。"
            )
            if limit is None:
                self.input.setPlainText(text)
            return
        self.note("我" if limit is None else "本机试算", text)
        serial = w.docs.edit_serial
        m = replace(self.focus_model) if self.focus_model else None
        store = w._store
        selected = self.run
        history = self.chat.messages.copy()
        connection = w._studio.connection
        ticket = object()
        self.checkpoint = ticket
        self.notice.setText("正在准备本机任务…" if limit is not None else "等待模型回复…")

        def load() -> RunRecord | None:
            if m and isinstance(store, ProjectFile):
                rid = selected or next(
                    (r for k, r, _ in reversed(store.history()) if k == m.key), ""
                )
                if rid:
                    return store.load_run(rid)
            return None

        def progress(text: str) -> None:
            self.progress.emit(ticket, text)

        def work(stop: Callable[[], bool]) -> tuple[str, Trials | None]:
            trials = Trials(m, stop, progress, edit_serial=serial) if m else None
            if limit is not None:
                if not trials or selected:
                    raise ValueError("请在当前 PID 草稿中试算")
                result = trials.tune(limit)
                gap = result.scores["overshoot_pct"] - limit
                return (
                    f"最优候选仍高于目标 {gap:.3g} 个百分点。"
                    if gap > 0
                    else "本轮找到满足超调目标的候选。"
                ), trials
            server = ReviewServer(trials, load, not selected) if trials else None
            return answer(provider_client(connection), history, server, stop, progress), trials

        def done(result: tuple[str, Trials | None]) -> None:
            reply, trials = result
            if self.checkpoint is not ticket or w._store is not store:
                return
            self.note("助手" if limit is None else "本机结果", reply)
            self.notice.setText("完成")
            if trials and trials.chosen:
                self.review(trials)

        self.job.start(work, done)

    def review(self, trials: Trials) -> None:
        proposal = trials.chosen
        if not proposal:
            return
        if not self.valid(trials):
            self.notice.setText("本次试算的模型或数据已发生变化，请重新试算。")
            return
        self.candidate = trials
        base = trials.candidates[0]
        doc = tomllib.loads(trials.draft.source)
        lines: list[str] = []
        for k, v in proposal.changes.items():
            if k == "parameters" and len(v) == 3:
                lines.append(
                    "   ".join(
                        f"{gain}   {old:.6g} → {new:.6g}"
                        for gain, old, new in zip(("Kp", "Ki", "Kd"), doc[k], v, strict=True)
                        if old != new
                    )
                )
            else:
                lines.append(f"{k}   {doc[k]} → {v}")
        if base.curve and proposal.curve:
            self.chart.set_theme(self.w._vm.theme)
            self.chart.set_response(proposal.curve, base.curve)
            self.chart.show()
            for k, label, unit in (
                ("overshoot_pct", "超调", "%"),
                ("settling_time", "稳定时间", " s"),
                ("final_error", "终值误差", ""),
            ):
                numbers = [
                    ("未稳定" if k == "settling_time" else "不适用")
                    if item.scores[k] is None
                    else f"{item.scores[k]:.4g}{unit}"
                    for item in (base, proposal)
                ]
                lines.append(label + "   " + " → ".join(numbers))
        else:
            lines.extend([f"原结果 {base.scores}", f"试算结果 {proposal.scores}"])
        summary = "\n".join(lines)
        heading = f"试算对比 · 候选 {proposal.number}"
        self.note(heading, summary)
        self.text.setPlainText(heading + "\n" + summary)
        self.tune.hide()
        self.model.hide()
        self.input.hide()
        self.send.hide()
        self.apply.show()
        self.discard.show()
        self.notice.setText(
            ("虚线为基准，实线为候选。" if proposal.curve else "") + "应用后可在工程菜单撤销。"
        )
        self.place()

    def valid(self, trials: Trials) -> bool:
        m = self.w.docs.book.current
        return bool(
            m
            and not self.run
            and self.w.docs.edit_serial == trials.edit_serial
            and not self.w.docs.incomplete
            and revision(m) == trials.version
            and m.source == trials.draft.source
            and self.project == self.chat.scope[1]
        )

    def invalidate(self) -> None:
        if self.candidate and not self.w.docs.muted and not self.valid(self.candidate):
            self.reject()
            self.notice.setText("参数已改动，请重新试算。")

    def reject(self) -> None:
        if self.candidate:
            self.notice.setText("候选已放弃，草稿未更改。")
            self.render()
        self.candidate = None
        self.model.show()
        self.input.show()
        self.send.setVisible(not self.job.is_busy)
        self.chart.hide()
        self.apply.hide()
        self.discard.hide()
        self.tune.setVisible(
            bool(self.focus_model and family(self.focus_model.source) == "dynamic" and not self.run)
        )
        self.place()

    def accept(self) -> None:
        t = self.candidate
        docs = self.w.docs
        m = docs.book.current
        if not t or not t.chosen or not m:
            return
        if not self.valid(t):
            self.reject()
            self.notice.setText("候选已过期，请重新试算")
            return
        if self.w._bridge.is_busy or self.w._studio.jobs.is_busy or docs.jobs.is_busy:
            self.notice.setText("请等当前运行完成")
            return
        self.reject()
        docs.apply_trial(t.chosen.source)
        self.note("已采纳", f"候选 {t.chosen.number}，将正式运行。")
        self.w._studio.snapshot = {"source": "review", "candidate": t.chosen.number}
        self.w._studio.run(True)
