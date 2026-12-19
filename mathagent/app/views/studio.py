"""Shared model document, command line, result inspector and optional AI drawer."""

from __future__ import annotations

import re
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QSettings, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import workspace as W
from mathagent.app.i18n import zh_CN as T
from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.app.views.assistant_panel import (
    ControlEditor,
    RunTrace,
    SampleEditor,
    generate,
    skill_info,
)
from mathagent.app.views.model_builder import ModelBuilder
from mathagent.app.views.script_editor import STARTERS, BlankSheet, Editor, button, label
from mathagent.app.views.widgets import ChatInput, set_property
from mathagent.core.contracts import JsonObject, new_id
from mathagent.core.dynamic_types import TimeResponse
from mathagent.core.fit_types import CurveFitProblem, FitPlot, FitSolution
from mathagent.services._jsonio import atomic_write_text
from mathagent.services.model_codec import AnySolution
from mathagent.services.model_script import (
    EXAMPLES,
    GUIDE,
    ScriptModel,
    fit_plot,
    parse_script,
    read_samples,
)
from mathagent.services.model_templates.blueprint import Blueprint, new_blueprint, read_blueprint
from mathagent.services.providers import Connection
from mathagent.services.resources import Theme, tokens_for
from mathagent.services.solve_feedback import solve_hint
from mathagent.viz.fit_chart import FitChart
from mathagent.viz.result_plot import BarChart, value_series
from mathagent.viz.time_response import TimeResponseChart


class Studio(QWidget):
    prompt: ChatInput
    attach: QCheckBox
    feedback: QLabel
    trace: RunTrace
    control_form: ControlEditor
    sample_form: SampleEditor
    submit = Signal(object, object)
    configure = Signal()
    history = Signal()
    drawerChanged = Signal(bool)
    cancelAssistant = Signal()
    documentLoaded = Signal(str, str)
    messageAdded = Signal(str, str)
    chatReset = Signal()
    loading = False

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        self._followup = ""
        self._last_request = ""
        self._last_input = ""
        self._previous: tuple[str, str, JsonObject] | None = None
        self._edited_in_place = False
        self._question = ""
        self.setObjectName("studio")
        self.jobs = WorkbenchJobs(self)
        self.jobs.failed.connect(self.fail)
        self.plot_jobs = WorkbenchJobs(self)
        self.plot_jobs.failed.connect(lambda message: self.log("绘图失败 · " + message, True))
        self.snapshot: JsonObject = {}
        self.active: ScriptModel | None = None
        self.expert = True
        self.connection = Connection("deepseek")
        self._busy = False
        self._ai_pending = False
        self.solving_proposal = False
        self.control_enabled = False
        self._name = "未命名"
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        self.file_actions = QWidget()
        tools = QHBoxLayout(self.file_actions)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(5)
        self.new = QPushButton("新建")
        self.new.setObjectName("fileMenu")
        menu = QMenu(self.new)
        menu.addAction("空白文档", lambda: self.create_model(""))
        for key, (caption, _) in STARTERS.items():
            menu.addAction(caption, lambda k=key: self.create_model(k))
        self.new.setMenu(menu)
        tools.addWidget(self.new)
        self.open_file = button("打开", self._open)
        self.save_file = button("导出源码", self._save)
        self.csv = button("导入 CSV", self._csv)
        self.csv.setToolTip("将两列 x、y 样本导入拟合模型")
        for item in (self.open_file, self.save_file, self.csv):
            tools.addWidget(item)
        self.examples = QMenu(self)
        for name, source in EXAMPLES.items():
            self.examples.addAction(name, lambda n=name, s=source: self.load(s, n))
        self.templates = QPushButton("我的模板")
        self.templates.setObjectName("fileMenu")
        self.template_menu = QMenu(self.templates)
        self.template_menu.aboutToShow.connect(self._templates)
        self.templates.setMenu(self.template_menu)
        tools.addWidget(self.templates)
        more = QPushButton("更多")
        more.setObjectName("fileMenu")
        utilities = QMenu(more)
        self.examples.setTitle("示例演示")
        utilities.addMenu(self.examples)
        utilities.addAction("模型语法", self._guide)
        more.setMenu(utilities)
        tools.addWidget(more)
        toolbar.addWidget(self.file_actions)
        toolbar.addStretch()
        self.validate = button("检查", lambda: self.run(False))
        self.execute = button("运行", lambda: self.run(True), "focalAction")
        self.execute.setToolTip("运行模型 · Ctrl+Enter")
        toolbar.addWidget(self.validate)
        toolbar.addWidget(self.execute)
        self.toggle = button("建模助手", self._toggle, "assistantToggle")
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        toolbar.addWidget(self.toggle)
        root.addLayout(toolbar)
        row = QHBoxLayout()
        row.setSpacing(10)
        root.addLayout(row, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(5)
        stack = QVBoxLayout()
        stack.setSpacing(8)
        row.addLayout(stack, 1)
        stack.addWidget(self.splitter, 1)
        self.sheet = QFrame()
        self.sheet.setObjectName("editorPanel")
        body = QVBoxLayout(self.sheet)
        body.setContentsMargins(1, 1, 1, 1)
        body.setSpacing(0)
        self.title_bar = QWidget()
        title = QHBoxLayout(self.title_bar)
        title.setContentsMargins(13, 6, 10, 6)
        self.title = label("未命名.toml", "fieldTitle")
        self.title.setMinimumWidth(0)
        self.position = label("")
        title.addWidget(self.title, 1)
        title.addWidget(self.position)
        self.find_source = button(W.SEARCH, self._open_find, "taskAction")
        self.find_source.setToolTip("Ctrl+F")
        title.addWidget(self.find_source)
        self.visual = button("搭建", self._show_builder, "sheetMode")
        self.source = button("源码", lambda: self._page(self.editor), "sheetMode")
        for choice in (self.visual, self.source):
            choice.setCheckable(True)
            title.addWidget(choice)
        body.addWidget(self.title_bar)
        self.find_panel = QWidget()
        search = QHBoxLayout(self.find_panel)
        search.setContentsMargins(12, 0, 12, 6)
        self.query = QLineEdit()
        self.query.setAccessibleName(W.SEARCH)
        self.query.setPlaceholderText(W.SEARCH)
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self._find_next)
        self.match_status = label("")
        self.query.textChanged.connect(self.match_status.clear)
        search.addWidget(self.query, 1)
        search.addWidget(self.match_status)
        search.addWidget(button("下一处", self._find_next, "taskAction"))
        search.addWidget(button("关闭", self._close_find))
        dismiss = QShortcut(QKeySequence("Esc"), self.find_panel)
        dismiss.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        dismiss.activated.connect(self._close_find)
        self.find_panel.hide()
        body.addWidget(self.find_panel)
        self.pages = QStackedWidget()
        self.blank = BlankSheet()
        self.blank.requested.connect(self.create_model)
        self.editor = Editor()
        find = QShortcut(QKeySequence.StandardKey.Find, self.editor)
        find.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find.activated.connect(self._open_find)
        self.builder = ModelBuilder()
        self.builder.importCsv.connect(self._csv)
        self.builder.edited.connect(self._from_builder)
        self.pages.addWidget(self.blank)
        self.pages.addWidget(self.editor)
        self.pages.addWidget(self.builder)
        body.addWidget(self.pages, 1)
        self.splitter.addWidget(self.sheet)
        self.inspector = self._inspector()
        self.splitter.addWidget(self.inspector)
        self.inspector.hide()
        self.splitter.setSizes([540, 460])
        stack.addWidget(self._console())
        self.drawer = self._drawer()
        row.addWidget(self.drawer)
        self.editor.document().contentsChange.connect(self._changed)
        self.editor.cursorPositionChanged.connect(self._cursor)
        self.set_busy(False)
        self._page(self.blank)
        self.log("选择模型类型，或在右侧描述要解决的问题。")
        for keys, callback in (
            ("Ctrl+O", self.open_file.click),
            ("Ctrl+Alt+S", self.save_file.click),
            ("Ctrl+L", self.toggle.click),
            ("F5", self.execute.click),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)

    def heightForWidth(self, width: int) -> int:
        # The surrounding QScrollArea must allow the chat and trace to shrink
        # below their preferred heights. Each has its own vertical scrollbar.
        return self.minimumSizeHint().height()

    def _inspector(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("editorPanel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 8)
        heading = QHBoxLayout()
        self.result_title = label("工作区", "fieldTitle")
        heading.addWidget(self.result_title, 1)
        heading.addWidget(button("历史与导出", self.history.emit, "studioAction"))
        heading.addWidget(button("收起", frame.hide))
        layout.addLayout(heading)
        self.charts = QStackedWidget()
        self.fit = FitChart()
        self.bars = BarChart()
        self.bars.setMinimumHeight(190)
        self.response = TimeResponseChart()
        self.response.setMinimumSize(290, 190)
        for chart in (self.fit, self.bars, self.response):
            self.charts.addWidget(chart)
        self.charts.hide()
        layout.addWidget(self.charts, 3)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["字段", "值"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setMinimumHeight(78)
        self.table.setObjectName("sheetTable")
        self.table.setAccessibleName("工作区变量")
        self.table.setAlternatingRowColors(True)
        self.table.setToolTip("双击变量定位到源码")
        self.table.cellDoubleClicked.connect(self._locate)
        layout.addWidget(self.table, 2)
        return frame

    def _console(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("consoleBar")
        layout = QVBoxLayout(frame)
        layout.setSpacing(4)
        layout.setContentsMargins(14, 8, 62, 9)
        frame.setMinimumHeight(46)
        self.output = label("", "studioMessage")
        self.output.setWordWrap(True)
        self.output.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.output.setMinimumHeight(24)
        self.output.setMaximumHeight(58)
        layout.addWidget(self.output)
        self.command = QLineEdit()
        self.command.setObjectName("commandLine")
        self.command.setPlaceholderText("命令行    run  /  check  /  set 字段 = 新值  /  undo")
        self.command.returnPressed.connect(self._command)
        layout.addWidget(self.command)
        return frame

    def _drawer(self) -> QStackedWidget:
        self.drawer_pages = QStackedWidget()
        pane = QFrame()
        pane.setObjectName("assistantPane")
        pane.setFixedWidth(304)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.addWidget(label("建模助手", "sheetHeading"))
        header.addStretch()
        self.clear_chat = button("新对话", self._clear_chat)
        self.past_chat = button("历史", lambda: None)
        header.addWidget(self.past_chat)
        header.addWidget(self.clear_chat)
        header.addWidget(button("收起", self.toggle.click))
        layout.addLayout(header)
        self.chat = QTextBrowser()
        self._chat_colors = tokens_for("dark")
        self.chat.setObjectName("conversation")
        self.chat.setAccessibleName("建模对话记录")
        self.chat.setOpenLinks(False)
        self.chat.setMinimumHeight(60)
        self.chat.verticalScrollBar().rangeChanged.connect(self._latest)
        layout.addWidget(self.chat, 1)
        self.welcome = QWidget()
        welcome = QVBoxLayout(self.welcome)
        welcome.setContentsMargins(6, 0, 6, 0)
        welcome.addStretch()
        welcome.addWidget(label("想解决什么问题？", "chatHeading"))
        intro = label(T.ASSISTANT_INTRO)
        intro.setWordWrap(True)
        welcome.addWidget(intro)
        for example in ("直流电机调速 PID", "温度控制 PID", "水箱液位 PID"):
            action = button(
                example,
                partial(self._example_prompt, example),
                "providerButton",
            )
            welcome.addWidget(action, 0, Qt.AlignmentFlag.AlignLeft)
        welcome.addStretch()
        layout.addWidget(self.welcome, 1)
        self.chat.hide()
        self.parameters = button("修改参数表", self._parameters, "providerButton")
        self.parameters.hide()
        self.trace = RunTrace(self.parameters)
        layout.addWidget(self.trace)
        self.feedback = label("", "sheetHint")
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.provider = button("配置供应商", self.configure.emit, "providerButton")
        sources = QHBoxLayout()
        sources.addWidget(self.provider, 1)
        self.sample_form = SampleEditor()
        self.paste_samples = button("粘贴拟合数据", self._samples, "providerButton")
        sources.addWidget(self.paste_samples)
        layout.addLayout(sources)
        composer = QFrame()
        composer.setObjectName("chatComposer")
        compose = QVBoxLayout(composer)
        compose.setContentsMargins(10, 8, 10, 10)
        self.prompt = ChatInput()
        self.prompt.setObjectName("assistantPrompt")
        self.prompt.setAccessibleName("一句话建模")
        self.prompt.setPlaceholderText("例如，帮我建一个电机 PID")
        self.prompt.setToolTip(T.CHAT_KEYS)
        self.prompt.setFixedHeight(62)
        compose.addWidget(self.prompt)
        actions = QHBoxLayout()
        self.attach = QCheckBox("修改当前模型")
        self.attach.toggled.connect(self._update_send)
        self.attach.setToolTip("仅本次发送模型全文，先检查修改差异与本机试算结果，再决定是否应用")
        actions.addWidget(self.attach)
        actions.addStretch()
        self.send = button("生成并运行", self.generate, "focalAction")
        self.send.setToolTip(T.ASSISTANT_HINT)
        self.stop = button("停止", self.cancelAssistant.emit, "taskAction")
        actions.addWidget(self.stop)
        actions.addWidget(self.send)
        self.prompt.textChanged.connect(self._update_send)
        self.prompt.submitted.connect(self.send.click)
        compose.addLayout(actions)
        layout.addWidget(composer)
        links = QHBoxLayout()
        self.recall = button("重用提问", self._recall, "providerButton")
        self.recall.setToolTip("取回上次提问，修改后再发送")
        self.recall.hide()
        self.revert = button("恢复上个模型", self._revert, "providerButton")
        self.revert.hide()
        links.addWidget(self.recall)
        links.addStretch()
        links.addWidget(self.revert)
        self.key_hint = label(T.CHAT_KEYS)
        self.toggle.setToolTip("切换建模助手    Ctrl+L")
        links.addWidget(self.key_hint)
        layout.addLayout(links)
        self.drawer_pages.addWidget(pane)
        self.control_form = ControlEditor()
        self.control_form.setObjectName("assistantPane")
        self.control_form.back.connect(lambda: self.drawer_pages.setCurrentIndex(0))
        self.control_form.applied.connect(lambda form: generate(self, form))
        self.drawer_pages.addWidget(self.control_form)
        self.sample_form.back.connect(lambda: self.drawer_pages.setCurrentIndex(0))
        self.sample_form.applied.connect(lambda data: generate(self, samples=data))
        self.drawer_pages.addWidget(self.sample_form)
        self.drawer_pages.setFixedWidth(304)
        self.slide = QVariantAnimation(self)
        self.slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.slide.valueChanged.connect(self.drawer_pages.setFixedWidth)
        self.slide.finished.connect(lambda: self.drawer_pages.setVisible(self.toggle.isChecked()))
        return self.drawer_pages

    def _samples(self) -> None:
        self.sample_form.error.clear()
        self.drawer_pages.setCurrentWidget(self.sample_form)
        self.sample_form.data.setFocus()

    def _example_prompt(self, text: str) -> None:
        self.prompt.setPlainText(text)
        self.prompt.setFocus()

    def _update_send(self) -> None:
        self.send.setText("预览修改" if self.attach.isChecked() else "生成并运行")
        self.send.setToolTip(
            "在副本上试算，确认后再应用并运行" if self.attach.isChecked() else T.ASSISTANT_HINT
        )
        self.send.setEnabled(not self._busy and bool(self.prompt.toPlainText().strip()))

    def remember_question(self, text: str) -> None:
        self._question = text
        self.recall.show()
        self.key_hint.hide()

    def _recall(self) -> None:
        if self.prompt.toPlainText() != self._question:
            self.prompt.appendPlainText(self._question)
        self.prompt.moveCursor(QTextCursor.MoveOperation.End)
        self.prompt.setFocus()

    def _revert(self) -> None:
        if self._previous is None or self._busy:
            return
        if self._edited_in_place:
            source, _, snapshot = self._previous
            self.revise(source, snapshot)
            self._page(self.editor)
        else:
            self.load(*self._previous)
        self.log("已恢复生成前的模型源码，可切回搭建视图或重新运行。")

    def revise(self, source: str, snapshot: JsonObject) -> None:
        """One undoable editor transaction, preserving the document's identity."""
        self.builder.reset_history()
        self.editor.replace_text(source)
        self.snapshot = snapshot
        self._followup = ""

    def _clear_chat(self) -> None:
        self._question = ""
        self._last_input = ""
        self._previous = None
        self.recall.hide()
        self.revert.hide()
        self.key_hint.show()
        self.sample_form.data.clear()
        self.sample_form.error.clear()
        self.drawer_pages.setCurrentIndex(0)
        self.control_enabled = False
        self.parameters.hide()
        self.trace.clear()
        self.chat.clear()
        self.chat.hide()
        self.prompt.clear()
        self.welcome.show()
        self.chatReset.emit()
        self._followup = self._last_request = ""
        self.attach.setChecked(False)
        self.feedback.setText(T.ASSISTANT_HINT)

    def _message(self, sender: str, text: str) -> None:
        self.messageAdded.emit(sender, text)
        self.welcome.hide()
        self.chat.show()
        cursor = self.chat.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.chat.document().isEmpty():
            cursor.insertText("\n\n")
        fmt = cursor.charFormat()
        fmt.setFontWeight(600)
        fmt.setForeground(QColor(self._chat_colors["ws_trace" if sender == "我" else "ws_accent"]))
        cursor.insertText(sender + "\n", fmt)
        fmt.setFontWeight(400)
        fmt.clearForeground()
        cursor.insertText(text, fmt)
        self.chat.setTextCursor(cursor)
        self.chat.ensureCursorVisible()
        QTimer.singleShot(0, self.chat, self._latest)

    def _latest(self) -> None:
        bar = self.chat.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _toggle(self) -> None:
        self.show_drawer(self.toggle.isChecked(), True)

    def show_drawer(self, show: bool, animate: bool = False) -> None:
        self.slide.stop()
        self.toggle.setChecked(show)
        target = 304 if show else 0
        self.drawer.setVisible(True)
        if animate and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self.slide.setDuration(190 if show else 145)
            self.slide.setStartValue(self.drawer.width())
            self.slide.setEndValue(target)
            self.slide.start()
        else:
            self.drawer.setFixedWidth(target)
            self.drawer.setVisible(show)
        self.drawerChanged.emit(show)

    def set_theme(self, theme: Theme) -> None:
        self.editor.set_theme(theme)
        self.fit.set_theme(theme)
        self.response.set_theme(theme)
        colors = tokens_for(theme)
        self._chat_colors = colors
        self.blank.set_theme(colors)
        self.builder.set_theme(colors)
        self.bars.set_theme_colors(
            *(
                colors[key]
                for key in ("ws_accent", "ws_trace", "ws_ink", "ws_muted", "ws_plot_grid")
            )
        )

    def set_connection(self, connection: Connection) -> None:
        if self.connection != connection:
            self._followup = ""
            self.attach.setChecked(False)
        self.connection = connection
        title = self.provider.fontMetrics().elidedText(
            connection.label, Qt.TextElideMode.ElideRight, 78
        )
        self.provider.setText(title + "    ·    连接设置")
        self.provider.setToolTip(connection.label)
        self.feedback.setText(T.ASSISTANT_HINT)

    def set_expert(self, expert: bool) -> None:
        self.expert = expert
        self.command.setVisible(expert and self.pages.currentWidget() is self.editor)
        self.validate.setVisible(expert)
        if not expert:
            self.show_drawer(True)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for w in (
            self.file_actions,
            self.blank,
            self.builder,
            self.title_bar,
            self.command,
            self.recall,
            self.revert,
            self.provider,
            self.clear_chat,
            self.past_chat,
            self.control_form,
            self.sample_form,
            self.paste_samples,
            self.parameters,
            self.welcome,
        ):
            w.setEnabled(not busy)
        self._update_send()
        pending = busy and (self._ai_pending or self.solving_proposal)
        self.stop.setVisible(pending)
        self.send.setVisible(not pending)
        self.editor.setReadOnly(busy)
        ready = not busy and not self.editor.document().isEmpty()
        self.execute.setEnabled(ready)
        self.validate.setEnabled(ready)
        self.attach.setEnabled(ready)
        self.save_file.setEnabled(ready)

    def _open_find(self) -> None:
        self.find_panel.show()
        selection = self.editor.textCursor().selectedText()
        if selection:
            self.query.setText(selection)
        self.query.setFocus()
        self.query.selectAll()

    def _close_find(self) -> None:
        self.find_panel.hide()
        self.editor.setFocus()

    def _find_next(self) -> None:
        text = self.query.text()
        if not text:
            return
        document = self.editor.document()
        match = document.find(text, self.editor.textCursor().selectionEnd())
        if match.isNull():
            match = document.find(text)
        if match.isNull():
            self.match_status.setText(W.NOT_FOUND)
            return
        self.match_status.clear()
        self.editor.setTextCursor(match)
        self.editor.centerCursor()

    def _cursor(self) -> None:
        cursor = self.editor.textCursor()
        self.position.setText(f"行 {cursor.blockNumber()+1}    列 {cursor.positionInBlock()+1}")

    def _changed(self, _position: int, removed: int, added: int) -> None:
        if not (removed or added):
            return
        self.plot_jobs.cancel()
        self._previous = None
        self.revert.hide()
        self.control_enabled = False
        self.parameters.hide()
        self.drawer_pages.setCurrentIndex(0)
        self.inspector.hide()
        self.charts.hide()
        self.title.setText(self._name + "   ·   已修改")
        self.active = None
        self.set_busy(self._busy)
        self.log("文档已修改，按 Ctrl+Enter 运行。")

    def _guide(self) -> None:
        QMessageBox.information(self, "模型语法", GUIDE)

    def create_model(self, key: str) -> None:
        if key:
            sheet = new_blueprint(key)
            self.load(sheet.source(), STARTERS[key][0])
            self._install_sheet(sheet)
        else:
            self.load("", "未命名.toml")
            self.log("在「更多」中查看模型语法。")

    def _page(self, page: QWidget) -> None:
        set_property(self.sheet, "empty", "yes" if page is self.blank else "")
        self.pages.setCurrentWidget(page)
        self.title_bar.setVisible(page is not self.blank)
        self.source.setChecked(page is self.editor)
        self.visual.setChecked(page is self.builder)
        self.command.setVisible(self.expert and page is self.editor)
        self.position.setVisible(page is self.editor)
        self.find_source.setVisible(page is self.editor)
        self.find_panel.hide()
        if page is self.editor:
            self.editor.setFocus()

    def _show_builder(self) -> None:
        source = self.editor.toPlainText()
        if source and self.builder.original == source:
            self._page(self.builder)
            return
        self.visual.setChecked(False)
        self.jobs.start(lambda _: read_blueprint(source), self._install_sheet)

    def _install_sheet(self, sheet: Blueprint) -> None:
        self.builder.load(sheet, self.editor.toPlainText())
        self._page(self.builder)
        self.log("从组件库添加任务，双击单元格编辑。按 Ctrl+Enter 运行。")

    def _from_builder(self, text: str) -> None:
        if text != self.editor.toPlainText():
            self.editor.replace_text(text)
            if self._name in (caption for caption, _ in STARTERS.values()):
                self._name = STARTERS[self.builder.sheet.kind][0]
            self.title.setText(self._name + "   ·   已修改")

    def _flush_edit(self) -> None:
        widget = QApplication.focusWidget()
        if widget and self.builder.isAncestorOf(widget):
            widget.clearFocus()

    def load(
        self, source: str, name: str, snapshot: JsonObject | None = None, *, named: bool = False
    ) -> None:
        self._previous = None
        self.revert.hide()
        self.loading = True
        self._name = name
        self.builder.reset_history()
        self._page(self.editor)
        self._followup = ""
        # A model owns its own undo history. Never make the previous document
        # the first Ctrl+Z operation of the newly loaded model.
        self.editor.setPlainText(source)
        self.active = None
        self.inspector.hide()
        self.title.setText(name)
        self.title.setToolTip(name)
        self.snapshot = snapshot or {}
        self.drawer_pages.setCurrentIndex(0)
        self.control_enabled = skill_info(self.snapshot)[0] is not None
        self.parameters.setVisible(self.control_enabled)
        if not self._ai_pending:
            self.trace.clear()
            self.trace.setVisible(self.control_enabled)
        self.attach.setChecked(False)
        self.editor.setFocus()
        self._cursor()
        self.loading = False
        self.documentLoaded.emit(source, name if named else "")
        self.log("已载入文档   ·   Ctrl+Enter 运行，Ctrl+Z 撤销。")

    def reset(self) -> None:
        self.plot_jobs.cancel()
        self.builder.reset_history()
        self.editor.clear()
        self._clear_chat()
        self.snapshot = {}
        self.active = None
        self.title.setText("未命名.toml")
        self.position.clear()
        self._page(self.blank)
        self.inspector.hide()
        self.log("已打开工程")

    def _command(self) -> None:
        command = self.command.text().strip()
        if command in ("run", "check"):
            self.run(command == "run")
        elif command == "undo":
            self.editor.undo()
        elif command.startswith("set ") and "=" in command:
            name, _, value = command[4:].partition("=")
            if not name.strip():
                self.fail("请填写字段名")
                return
            cursor = self.editor.document().find(name.strip(), 0)
            pattern = re.compile(r"^\s*" + re.escape(name.strip()) + r"\s*=")
            while not cursor.isNull() and not pattern.match(cursor.block().text()):
                cursor = self.editor.document().find(name.strip(), cursor)
            if cursor.isNull() or not value.strip():
                self.fail("找不到字段或缺少新值，请检查 set 命令")
                return
            cursor.select(QTextCursor.SelectionType.LineUnderCursor)
            cursor.insertText(f"{name.strip()} = {value.strip()}")
            self.editor.setTextCursor(cursor)
        else:
            self.fail("命令可用 run、check、set 字段 = 新值 或 undo")
            return
        self.command.clear()

    def _locate(self, row: int, _column: int) -> None:
        key = self.table.item(row, 0).text()
        cursor = self.editor.document().find(key + " =")
        if not cursor.isNull():
            self._page(self.editor)
            self.editor.setTextCursor(cursor)
            self.editor.setFocus()

    def log(self, message: str, error: bool = False) -> None:
        self.output.setText(message[:168])
        self.output.setToolTip(message)
        set_property(self.output, "state", "bad" if error else "")

    def fail(self, message: str) -> None:
        if self._ai_pending and self.drawer_pages.currentWidget() in (
            self.control_form,
            self.sample_form,
        ):
            self.log("当前模型保持不变，可调整右侧输入后重新运行。")
        else:
            self.log(message, True)
        if self._ai_pending or self.solving_proposal:
            self.trace.finish(message)
        if self.solving_proposal:
            self.solving_proposal = False
            self._message("本机求解", message)
            self.feedback.clear()
        if self._ai_pending:
            self._message("建模助手", message)
            self.feedback.clear()
            if self.drawer_pages.currentWidget() is self.control_form:
                self.control_form.show_error(message)
            elif self.drawer_pages.currentWidget() is self.sample_form:
                self.sample_form.error.setText(message)
            elif message.startswith("请补充或调整条件"):
                self._followup = self._last_request + "\n助手追问：" + message + "\n补充："
            elif self.prompt.document().isEmpty():
                self.prompt.setPlainText(self._last_input)
                self.prompt.moveCursor(QTextCursor.MoveOperation.End)
        self._ai_pending = False

    def _open(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "打开模型", "", "模型文档 (*.toml *.txt)")
        if path:
            self._open_path(Path(path))

    def _open_path(self, file: Path, template: bool = False) -> None:
        def read(_: object) -> str:
            if file.stat().st_size > 2000000:
                raise ValueError("文件超过 2 MB，请缩小模型")
            return file.read_text(encoding="utf-8-sig")

        def opened(text: str) -> None:
            self.load(text, file.stem if template else file.name, named=True)
            if template:
                self._show_builder()

        self.log("正在打开…")
        self.jobs.start(read, opened)

    def _template_paths(self) -> list[str]:
        saved = self.settings.value("studio/templates", [])
        return [str(path) for path in saved] if isinstance(saved, list) else []

    def _templates(self) -> None:
        self.template_menu.clear()
        save = QAction("将当前模型存为模板…", self.template_menu)
        save.triggered.connect(lambda: self._save(True))
        self.template_menu.addAction(save)
        save.setEnabled(not self.editor.document().isEmpty())
        self.template_menu.addSeparator()
        for path in self._template_paths():
            file = Path(path)
            action = QAction(file.stem, self.template_menu)
            action.triggered.connect(lambda checked=False, f=file: self._open_path(f, True))
            self.template_menu.addAction(action)
            action.setToolTip(path)

    def _save(self, template: bool = False) -> None:
        self._flush_edit()
        name = "模板" if template else "模型"
        path, _ = QFileDialog.getSaveFileName(
            self, "另存" + name, name + ".toml", "模型文档 (*.toml)"
        )
        if path:
            text = self.editor.toPlainText()
            self.log("正在保存…")

            def saved(_: object) -> None:
                if template:
                    paths = list(dict.fromkeys([path, *self._template_paths()]))
                    self.settings.setValue("studio/templates", paths)
                self.log("已保存 " + path)

            self.jobs.start(lambda _: atomic_write_text(Path(path), text), saved)

    def _csv(self) -> None:
        self._flush_edit()
        path, _ = QFileDialog.getOpenFileName(self, "导入两列 x、y 样本", "", "CSV (*.csv)")
        if path:
            source = self.editor.toPlainText() or new_blueprint("fit").source()
            visual = self.pages.currentWidget() is not self.editor
            self.log("正在读取样本…")

            def imported(text: str) -> None:
                self.load(text, Path(path).stem + " · 公式拟合")
                if visual:
                    self._show_builder()

            self.jobs.start(
                lambda stop: read_samples(Path(path), source, stop),
                imported,
            )

    def generate(self) -> None:
        generate(self)

    def _parameters(self) -> None:
        skill, values = skill_info(self.snapshot)
        if skill and self.control_enabled:
            if self.trace.toggle.isChecked():
                self.trace.toggle.click()
            self.control_form.populate(skill, values)
            self.drawer_pages.setCurrentWidget(self.control_form)
            self.control_form.entries["target"].setFocus()

    def run(self, execute: bool) -> None:
        if self._busy:
            return
        self._flush_edit()
        source = self.editor.toPlainText()
        self.log("正在校验模型…")
        self.jobs.start(lambda _: parse_script(source), lambda draft: self._accept(draft, execute))

    def _rows(self, rows: tuple[tuple[str, str], ...]) -> None:
        self.table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 1:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                item.setToolTip(text)
                self.table.setItem(row, col, item)

    def _accept(self, draft: ScriptModel, execute: bool) -> None:
        self.plot_jobs.cancel()
        self.active = draft
        self.inspector.show()
        self.charts.hide()
        self.result_title.setText("模型字段")
        self._rows(draft.fields)
        if not execute:
            self.log("文档校验通过   ·   双击字段可定位到编辑区。")
            return
        if self.snapshot.get("script") != draft.source and self.snapshot.get("script") is not None:
            self.snapshot = {"parent_revision_id": self.snapshot.get("revision_id")}
        self.snapshot.setdefault("revision_id", new_id("rev"))
        self.snapshot.setdefault("source", "editor")
        self.snapshot["script"] = draft.source
        self.log("正在本机求解…")
        self.submit.emit(draft.model, self.snapshot.copy())

    def restore(
        self, draft: ScriptModel, snapshot: JsonObject, solution: AnySolution | None
    ) -> None:
        self.load(draft.source, "历史模型", snapshot)
        self._accept(draft, False)
        if solution is not None:
            self.display(solution)

    def display(self, solution: AnySolution) -> None:
        if self.active is None:
            return
        self.inspector.show()
        self.result_title.setText("运行结果")
        self.charts.show()
        if isinstance(solution, TimeResponse):
            self.charts.setCurrentWidget(self.response)
            self.response.set_response(solution)
            self._rows(
                tuple(
                    (W.RESPONSE_FIELDS.get(k, k), f"{v:.6g}")
                    for k, v in solution.scores.items()
                    if isinstance(v, int | float)
                )
            )
            message = f"仿真完成    目标 {solution.target:g}    输出终值 {solution.output[-1]:.6g}"
        elif solution.solve_status not in ("optimal", "local_converged", "fitted"):
            self.charts.hide()
            self.result_title.setText("模型字段")
            message = solve_hint(solution.solve_status)
            self.log(message)
            if self.solving_proposal:
                self.solving_proposal = False
                self.trace.finish(message)
                self._message("本机求解", message)
                self.feedback.setText("可调整条件后重新运行。")
            return
        else:
            if isinstance(solution, FitSolution):
                values = solution.parameters
                message = (
                    f"拟合完成    残差平方和 {solution.rss:.6g}"
                    if solution.rss is not None
                    else "拟合完成"
                )
                model = self.active.model
                if isinstance(model, CurveFitProblem):
                    self.charts.hide()
                    self.plot_jobs.start(lambda _: fit_plot(model, values), self._draw_fit)
            else:
                values = solution.values
                status = "局部收敛" if solution.solve_status == "local_converged" else "最优解"
                message = f"{status}    目标值 {solution.objective}"
                self.charts.setCurrentWidget(self.bars)
                self.bars.set_series(value_series(values))
            self._rows(tuple((k, f"{v:.9g}") for k, v in values.items()))
        self.log(message + "    ·    修订 " + str(self.snapshot.get("revision_id", ""))[:12])
        if self.snapshot.get("source") == "natural_language":
            if self.solving_proposal:
                self.solving_proposal = False
                self.trace.finish("本机求解完成")
            skill, _ = skill_info(self.snapshot)
            if skill and isinstance(solution, TimeResponse):
                message = f"目标 {solution.target:g}，终值 {solution.output[-1]:.6g} {skill.unit}"
                if self.snapshot.get("operating_limit"):
                    message += "\n" + str(self.snapshot["operating_limit"])
            if isinstance(solution, FitSolution) and self.snapshot.get("skill") == "fit_samples":
                message += "\n" + "，".join(
                    f"{k} = {v:.6g}" for k, v in solution.parameters.items()
                )
            self._message("本机求解", message)
            hint = "勾选「修改当前模型」可继续调整。"
            if self.snapshot.get("skill") == "fit_samples":
                hint = "点击「粘贴拟合数据」可更换样本。"
            self.feedback.setText(T.CONTROL_RESULT_HINT if skill else hint)

    def _draw_fit(self, plot: FitPlot) -> None:
        self.charts.show()
        self.charts.setCurrentWidget(self.fit)
        self.fit.display(plot)
