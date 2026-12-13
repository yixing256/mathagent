"""Shared model document, command line, result inspector and optional AI drawer."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QSettings, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.app.views.model_builder import ModelBuilder
from mathagent.app.views.script_editor import STARTERS, BlankSheet, Editor, button, label
from mathagent.app.views.widgets import set_property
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
from mathagent.services.script_assistant import generate_script
from mathagent.viz.fit_chart import FitChart
from mathagent.viz.result_plot import BarChart, value_series
from mathagent.viz.time_response import TimeResponseChart


class Studio(QWidget):
    submit = Signal(object, object)
    configure = Signal()
    history = Signal()
    drawerChanged = Signal(bool)

    def __init__(self, settings: QSettings) -> None:
        super().__init__()
        self.settings = settings
        self._followup = ""
        self._last_request = ""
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
        self.save_file = button("另存为", self._save)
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
        self.toggle = button("AI 助手", self._toggle, "assistantToggle")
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
        self.visual = button("搭建", self._show_builder, "sheetMode")
        self.source = button("源码", lambda: self._page(self.editor), "sheetMode")
        for choice in (self.visual, self.source):
            choice.setCheckable(True)
            title.addWidget(choice)
        body.addWidget(self.title_bar)
        self.pages = QStackedWidget()
        self.blank = BlankSheet()
        self.blank.requested.connect(self.create_model)
        self.editor = Editor()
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
            ("Ctrl+S", self.save_file.click),
            ("Ctrl+L", self.toggle.click),
            ("F5", self.execute.click),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)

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
        self.table.cellDoubleClicked.connect(self._locate)
        layout.addWidget(self.table, 2)
        return frame

    def _console(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("consoleBar")
        layout = QVBoxLayout(frame)
        layout.setSpacing(4)
        layout.setContentsMargins(14, 8, 14, 9)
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

    def _drawer(self) -> QScrollArea:
        pane = QFrame()
        pane.setObjectName("assistantPane")
        pane.setFixedWidth(302)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(9)
        header = QHBoxLayout()
        header.addWidget(label("建模助手", "sheetHeading"))
        header.addStretch()
        self.clear_chat = button("新对话", self._clear_chat)
        header.addWidget(self.clear_chat)
        header.addWidget(button("收起", self.toggle.click))
        layout.addLayout(header)
        self.chat = QTextBrowser()
        self._chat_colors = tokens_for("dark")
        self.chat.setObjectName("conversation")
        self.chat.setAccessibleName("建模对话记录")
        self.chat.setOpenLinks(False)
        self.chat.setMinimumHeight(60)
        layout.addWidget(self.chat, 1)
        self.welcome = QWidget()
        welcome = QVBoxLayout(self.welcome)
        welcome.setContentsMargins(6, 0, 6, 0)
        welcome.addStretch()
        welcome.addWidget(label("想解决什么问题？", "chatHeading"))
        intro = label("写下目标、数据和限制条件。我会生成可编辑的模型，在本机检查并运行。")
        intro.setWordWrap(True)
        welcome.addWidget(intro)
        welcome.addStretch()
        layout.addWidget(self.welcome, 1)
        self.chat.hide()
        self.feedback = label("", "sheetHint")
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.provider = button("配置供应商", self.configure.emit, "providerButton")
        layout.addWidget(self.provider, 0, Qt.AlignmentFlag.AlignLeft)
        composer = QFrame()
        composer.setObjectName("chatComposer")
        compose = QVBoxLayout(composer)
        compose.setContentsMargins(10, 8, 10, 10)
        self.prompt = QPlainTextEdit()
        self.prompt.setObjectName("assistantPrompt")
        self.prompt.setAccessibleName("一句话建模")
        self.prompt.setPlaceholderText("描述建模需求…")
        self.prompt.setFixedHeight(82)
        compose.addWidget(self.prompt)
        actions = QHBoxLayout()
        self.attach = QCheckBox("附带当前模型")
        self.attach.setToolTip("发送完整的当前模型文档，供 AI 继续修改")
        actions.addWidget(self.attach)
        actions.addStretch()
        self.send = button("生成并运行", self.generate, "focalAction")
        self.send.setToolTip("发送问题给已选供应商 · Ctrl+Enter")
        actions.addWidget(self.send)
        compose.addLayout(actions)
        layout.addWidget(composer)
        layout.addWidget(label("Ctrl+Enter  发送      Ctrl+L  切换侧栏"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(pane)
        scroll.setFixedWidth(304)
        self.slide = QVariantAnimation(self)
        self.slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.slide.valueChanged.connect(scroll.setFixedWidth)
        self.slide.finished.connect(lambda: scroll.setVisible(self.toggle.isChecked()))
        return scroll

    def _clear_chat(self) -> None:
        self.chat.clear()
        self.chat.hide()
        self.prompt.clear()
        self.welcome.show()
        self._followup = self._last_request = ""
        self.attach.setChecked(False)
        self.feedback.clear()

    def _message(self, sender: str, text: str) -> None:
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
        QTimer.singleShot(0, self.chat, self.chat.ensureCursorVisible)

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
            connection.label, Qt.TextElideMode.ElideRight, 142
        )
        self.provider.setText(title + "    ·    连接设置")
        self.provider.setToolTip(connection.label)
        self.feedback.setText("" if connection.address else "首次使用请先设置模型连接。")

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
            self.send,
            self.prompt,
            self.provider,
            self.clear_chat,
        ):
            w.setEnabled(not busy)
        self.editor.setReadOnly(busy)
        ready = not busy and not self.editor.document().isEmpty()
        self.execute.setEnabled(ready)
        self.validate.setEnabled(ready)
        self.attach.setEnabled(ready)
        self.save_file.setEnabled(ready)

    def _cursor(self) -> None:
        cursor = self.editor.textCursor()
        self.position.setText(f"行 {cursor.blockNumber()+1}    列 {cursor.positionInBlock()+1}")

    def _changed(self, _position: int, removed: int, added: int) -> None:
        if not (removed or added):
            return
        self.plot_jobs.cancel()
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

    def load(self, source: str, name: str, snapshot: JsonObject | None = None) -> None:
        self._name = name
        self.builder.reset_history()
        self._page(self.editor)
        self._followup = ""
        self.editor.replace_text(source)
        self.active = None
        self.inspector.hide()
        self.title.setText(name)
        self.snapshot = snapshot or {}
        self.attach.setChecked(False)
        self.editor.setFocus()
        self._cursor()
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
        self.log(message, True)
        if self._ai_pending:
            self._message("建模助手", message)
            self.feedback.clear()
            if message.startswith("请补充或调整条件"):
                self._followup = self._last_request + "\n助手追问：" + message + "\n补充："
            else:
                self.prompt.setPlainText(self._last_input)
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
            self.load(text, file.stem if template else file.name)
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
        if self._busy:
            return
        self._flush_edit()
        self._last_input = self.prompt.toPlainText().strip()
        if not self._last_input:
            self.feedback.setText("写下需要建模或调整的问题。")
            self.prompt.setFocus()
            return
        sentence = self._followup + self._last_input
        self._last_request = sentence
        source = self.editor.toPlainText() if self.attach.isChecked() else ""
        connection = self.connection
        self._ai_pending = True
        self._message("我", self._last_input)
        self.prompt.clear()
        self.feedback.setText("正在生成模型…")
        self.log("正在请求 " + connection.label + "，可取消任务。")

        def generate(stop: Callable[[], bool]) -> tuple[ScriptModel, JsonObject, Blueprint]:
            draft, snapshot = generate_script(connection, sentence, source, stop)
            return draft, snapshot, read_blueprint(draft)

        def accepted(result: tuple[ScriptModel, JsonObject, Blueprint]) -> None:
            draft, snapshot, sheet = result
            if source:
                snapshot["parent_revision_id"] = self.snapshot.get("revision_id")
            self.load(draft.source, "AI 模型", snapshot)
            self._install_sheet(sheet)
            self._message(
                connection.model or connection.label,
                "已建好模型，正在本机求解。可在「搭建」中调整参数。",
            )
            self.feedback.clear()
            self._ai_pending = False
            self._accept(draft, True)

        self.jobs.start(generate, accepted)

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
                    (k, f"{v:.6g}")
                    for k, v in solution.scores.items()
                    if isinstance(v, int | float)
                )
            )
            message = f"仿真完成    目标 {solution.target:g}    输出终值 {solution.output[-1]:.6g}"
        elif solution.solve_status not in ("optimal", "local_converged", "fitted"):
            self.charts.hide()
            self.result_title.setText("模型字段")
            self.fail(
                " · ".join(
                    [str(solution.solve_status), *(issue.message for issue in solution.issues)]
                )
            )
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
            self._message("本机求解", message)
            self.feedback.setText("勾选「附带当前模型」可继续调整。")

    def _draw_fit(self, plot: FitPlot) -> None:
        self.charts.show()
        self.charts.setCurrentWidget(self.fit)
        self.fit.display(plot)
