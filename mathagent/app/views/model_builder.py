"""Interactive task library and editable model sheets."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QResizeEvent,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.views.script_editor import button, label
from mathagent.services.model_templates.blueprint import (
    CONTROLLERS,
    DOMAINS,
    FORMULAS,
    PLANTS,
    SENSES,
    Blueprint,
)
from mathagent.services.resources import tokens_for

_SYMBOLS = {
    "连续变量": "ℝ",
    "整数变量": "ℤ",
    "二元变量": "0/1",
    "上限约束": "≤",
    "下限约束": "≥",
    "等式约束": "=",
    "决策变量": "xᵢ",
    "平方和目标": "Σx²",
    "乘积目标": "∏",
    "拟合参数": "θ",
    "导入 CSV": "↳",
    "直线": "x",
    "二次多项式": "x²",
    "指数衰减": "e⁻ˣ",
    "对数曲线": "ln",
    "正弦曲线": "sin",
    "一阶系统": "s",
    "二阶系统": "s²",
    "阶跃输入": "u",
    "PID 控制": "Δ",
    "LQR 反馈": "K",
    "策略训练": "π",
}


def _symbol_icon(title: str, colors: dict[str, str]) -> QIcon:
    symbol = _SYMBOLS[title]
    pixmap = QPixmap(52, 44)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    font = QFont("Cambria Math")
    font.setPixelSize(34 if len(symbol) < 3 else 25)
    painter.setFont(font)
    color = "ws_orbit" if title.endswith("约束") or title in FORMULAS else "ws_trace"
    painter.setPen(QColor(colors[color]))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, symbol)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class TaskArea(QScrollArea):
    """A task can be dragged anywhere onto the worksheet. Its type determines its section."""

    dropped = Signal(str)

    def __init__(self, library: QListWidget) -> None:
        super().__init__()
        self.library = library
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.source() is self.library:
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.source() is self.library:
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        if event.source() is self.library and self.library.currentItem():
            event.acceptProposedAction()
            self.dropped.emit(self.library.currentItem().text())


class ModelBuilder(QWidget):
    edited = Signal(str)
    importCsv = Signal()
    simulate = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.sheet: Blueprint
        self.original = ""
        self._undo: list[Blueprint] = []
        self.fields: dict[str, QLineEdit] = {}
        self.tables: dict[str, QTableWidget] = {}
        self._sections: dict[str, QWidget] = {}
        self._collapsed: set[str] = set()
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("taskRail")
        self.sidebar.setFixedWidth(154)
        rail = QVBoxLayout(self.sidebar)
        rail.setContentsMargins(10, 12, 10, 12)
        rail.addWidget(label("组件库", "fieldTitle"))
        rail.addWidget(label("点选或拖到右侧"))
        self.library = QListWidget()
        self.library.setObjectName("taskLibrary")
        self.library.setAccessibleName("组件库")
        self._colors = tokens_for("dark")
        self.library.setIconSize(QSize(26, 22))
        self.library.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.library.setDragEnabled(True)
        self.library.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.library.itemClicked.connect(lambda item: self.apply_task(item.text()))
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            shortcut = QShortcut(QKeySequence(key), self.library)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._insert_selected)
        rail.addWidget(self.library, 1)
        root.addWidget(self.sidebar)
        page = QVBoxLayout()
        page.setContentsMargins(12, 4, 12, 8)
        root.addLayout(page, 1)
        header = QHBoxLayout()
        header.setSpacing(12)
        self.add = QPushButton("添加组件")
        self.add.setObjectName("taskAction")
        self.menu = QMenu(self.add)
        self.add.setMenu(self.menu)
        header.addWidget(self.add)
        self.summary = label("", "formulaPreview")
        self.summary.setMinimumWidth(0)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        header.addWidget(self.summary, 1)
        self.debug = button("在仿真台调试", self.simulate.emit, "taskAction")
        self.debug.setToolTip("用当前模型替换仿真台中的对象，继续调整参数")
        header.addWidget(self.debug)
        self.undo = button("撤销", self._undo_edit)
        self.undo.setToolTip("撤销上一步组件或字段修改 · Ctrl+Z")
        undo = QShortcut(QKeySequence.StandardKey.Undo, self)
        undo.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        undo.activated.connect(self.undo.click)
        header.addWidget(self.undo)
        page.addLayout(header)
        self.area = TaskArea(self.library)
        self.area.dropped.connect(self.apply_task)
        self.area.setObjectName("taskArea")
        page.addWidget(self.area, 1)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        compact = event.size().width() < 610
        self.sidebar.setVisible(not compact)
        self.add.setVisible(compact)

    def reset_history(self) -> None:
        self.original = ""
        self._undo.clear()
        self._collapsed.clear()

    def set_theme(self, colors: dict[str, str]) -> None:
        self._colors = colors
        for row, action in enumerate(self.menu.actions()):
            icon = _symbol_icon(action.text(), colors)
            action.setIcon(icon)
            self.library.item(row).setIcon(icon)

    def load(self, sheet: Blueprint, source: str) -> None:
        self.reset_history()
        self.sheet = sheet
        self.original = source
        self.debug.setVisible(sheet.kind == "dynamic")
        self.library.clear()
        self.menu.clear()
        if sheet.linear:
            tasks = ["连续变量", "整数变量", "二元变量", "上限约束", "下限约束", "等式约束"]
        elif sheet.kind == "fit":
            tasks = ["拟合参数", "导入 CSV", *FORMULAS]
        elif sheet.kind == "nonlinear":
            tasks = ["决策变量", "上限约束", "下限约束", "等式约束", "平方和目标", "乘积目标"]
        else:
            tasks = [*PLANTS, *(spec[0] for spec in CONTROLLERS.values())]
        for title in tasks:
            item = QListWidgetItem(title)
            item.setToolTip("应用" + title)
            self.library.addItem(item)
            self.menu.addAction(title, lambda t=title: self.apply_task(t))
        self.set_theme(self._colors)
        self._render()

    def _insert_selected(self) -> None:
        if item := self.library.currentItem():
            self.apply_task(item.text())

    def _remember(self) -> None:
        self._undo.append(deepcopy(self.sheet))
        del self._undo[:-24]

    def _undo_edit(self) -> None:
        if self._undo:
            self.sheet = self._undo.pop()
            self._render()
            self._commit()

    def _commit(self) -> None:
        self.original = self.sheet.source()
        self._preview()
        self.edited.emit(self.original)

    def _preview(self) -> None:
        sheet = self.sheet
        self.undo.setEnabled(bool(self._undo))
        if sheet.kind == "dynamic":
            preview = "ẋ = Ax + Bu     y = Cx + d"
        elif sheet.kind == "fit":
            preview = "y = " + sheet.fields["formula"]
        else:
            objective = sheet.fields.get("objective")
            if objective is None:
                terms = [f"{v[3]}·{v[0]}" for v in sheet.variables]
                if sheet.fields["constant"] != "0":
                    terms.append(sheet.fields["constant"])
                objective = " + ".join(terms).replace("+ -", "− ")
            preview = sheet.fields["direction"] + "   " + objective
        self.summary.setToolTip(preview)
        self.summary.setText(
            self.summary.fontMetrics().elidedText(preview, Qt.TextElideMode.ElideRight, 300)
        )
        if sheet.linear:
            names = ", ".join(v[0] for v in sheet.variables)
            self.order.setText("系数顺序    " + names)
            self.order.setToolTip(names)

    def apply_task(self, title: str) -> None:
        if title == "导入 CSV":
            self.importCsv.emit()
            return
        self._remember()
        sheet = self.sheet
        focus = "变量"
        if title.endswith("变量") or title == "拟合参数":
            sheet.add_variable(title[:2] if sheet.linear else "连续")
        elif title.endswith("约束"):
            focus = "约束"
            relation = {"上限": "<=", "下限": ">=", "等式": "="}[title[:2]]
            expression = (
                ", ".join("1" for _ in sheet.variables)
                if sheet.linear
                else " + ".join(row[0] for row in sheet.variables)
            )
            sheet.constraints.append([expression, relation, "1"])
        elif title in FORMULAS:
            sheet.set_curve(title)
            focus = "拟合公式"
        elif title in PLANTS:
            sheet.fields.update(PLANTS[title])
            if sheet.fields["mode"] == "lqr":
                sheet.set_controller("lqr")
            focus = "状态空间"
        elif sheet.kind == "dynamic":
            sheet.set_controller(next(key for key, spec in CONTROLLERS.items() if spec[0] == title))
            focus = "控制器"
        else:
            focus = "目标函数"
            sheet.fields["objective"] = (
                " + ".join(row[0] + "**2" for row in sheet.variables)
                if title == "平方和目标"
                else " * ".join(row[0] for row in sheet.variables)
            )
        self._collapsed.discard(focus)
        self._render(focus)
        self._commit()

    def _delete(self, key: str) -> None:
        row = self.tables[key].currentRow()
        if row < 0:
            return
        self._remember()
        if key == "变量":
            self.sheet.remove_variable(row)
        else:
            self.sheet.constraints.pop(row)
        self._render(key)
        self._commit()

    def _section(self, name: str, title: str = "") -> QVBoxLayout:
        heading = QHBoxLayout()
        caption = title or name
        toggle = QPushButton()
        toggle.setObjectName("sectionToggle")
        toggle.setCheckable(True)
        toggle.setChecked(name not in self._collapsed)
        toggle.setToolTip("展开或折叠" + name)
        heading.addWidget(toggle)
        heading.addStretch()
        self._layout.addLayout(heading)
        content = QWidget()
        content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._sections[name] = content
        # Attach the section before showing it, or Qt opens a temporary top-level window.
        self._layout.addWidget(content)

        def show(opened: bool) -> None:
            toggle.setText(("▾  " if opened else "▸  ") + caption)
            content.setVisible(opened)
            if opened:
                self._collapsed.discard(name)
            else:
                self._collapsed.add(name)

        show(toggle.isChecked())
        toggle.toggled.connect(show)
        if name in ("变量", "约束"):
            task = "上限约束" if name == "约束" else "决策变量"
            if name == "变量":
                task = {"linear": "连续变量", "integer": "整数变量", "fit": "拟合参数"}.get(
                    self.sheet.kind, task
                )
            heading.addWidget(button("添加", lambda: self.apply_task(task), "taskAction"))
            remove = button("删除所选", lambda: self._delete(name))
            rows = self.sheet.variables if name == "变量" else self.sheet.constraints
            remove.setEnabled(len(rows) > (1 if name == "变量" or self.sheet.linear else 0))
            heading.addWidget(remove)
        if name == "样本":
            heading.addWidget(button("导入 CSV", self.importCsv.emit, "taskAction"))
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 0, 4, 8)
        return layout

    def _field(self, form: QFormLayout, key: str, caption: str, hint: str = "") -> None:
        entry = QLineEdit()
        entry.setAcceptDrops(False)
        entry.setMaxLength(500000)
        entry.setText(self.sheet.fields[key])
        entry.setAccessibleName(caption)
        entry.setPlaceholderText(hint)
        entry.setToolTip(hint or caption)
        entry.editingFinished.connect(lambda: self._change(key, entry.text().strip()))
        form.addRow(caption, entry)
        self.fields[key] = entry

    def _change(self, key: str, value: str) -> None:
        if self.sheet.fields[key] != value:
            self._remember()
            self.sheet.fields[key] = value
            self._commit()

    def _table(self, key: str, headers: list[str], rows: list[list[str]]) -> None:
        variables = key == "变量"
        layout = self._section(key, "拟合参数" if self.sheet.kind == "fit" else key)
        if self.sheet.linear and not variables:
            self.order = label("")
            self.order.setWordWrap(True)
            layout.addWidget(self.order)
        table = QTableWidget(len(rows), len(headers))
        table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.SelectedClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        table.setObjectName("builderTable")
        table.setAccessibleName(key)
        table.setTabKeyNavigation(True)
        table.setToolTip("双击或按 F2 编辑，按 Tab 切换单元格")
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(32)
        table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setMinimumSectionSize(70)
        if not variables:
            for col in (1, 2):
                table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
                table.setColumnWidth(col, 80)
        table.horizontalHeader().setFixedHeight(34)
        table.setFixedHeight(
            38 + min(max(1, len(rows)), 6) * 32 + table.horizontalScrollBar().sizeHint().height()
        )
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                if headers[j] in ("类型", "关系"):
                    choice = QComboBox()
                    choice.addItems(DOMAINS if variables else SENSES)
                    choice.setCurrentText(value)
                    choice.currentTextChanged.connect(
                        lambda text, r=i, c=j: self._cell(rows, r, c, text)
                    )
                    table.setCellWidget(i, j, choice)
                else:
                    item = QTableWidgetItem(value)
                    if j and headers[j] not in ("系数", "表达式"):
                        item.setTextAlignment(
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                        )
                    table.setItem(i, j, item)
        table.itemChanged.connect(
            lambda item: self._cell(rows, item.row(), item.column(), item.text().strip())
        )
        if rows:
            table.setCurrentCell(len(rows) - 1, 0)
        layout.addWidget(table)
        self.tables[key] = table

    def _cell(self, rows: list[list[str]], row: int, column: int, text: str) -> None:
        if rows[row][column] != text:
            self._remember()
            rows[row][column] = text
            self._commit()

    def _optimization(self) -> None:
        form = QFormLayout()
        self._section("目标函数").addLayout(form)
        direction = QComboBox()
        direction.addItems(["最小化", "最大化"])
        direction.setCurrentIndex(int(self.sheet.fields["direction"] == "max"))
        direction.currentIndexChanged.connect(
            lambda i: self._change("direction", ("min", "max")[i])
        )
        form.addRow("方向", direction)
        if self.sheet.linear:
            self._field(form, "constant", "常数项")
            headers = ["名称", "下界", "上界", "目标系数", "类型"]
        else:
            self._field(form, "objective", "表达式", "支持 **、exp、log、sin、cos")
            headers = ["名称", "初值", "下界", "上界"]
        self._table("变量", headers, self.sheet.variables)
        self._table(
            "约束",
            ["系数" if self.sheet.linear else "表达式", "关系", "右端值"],
            self.sheet.constraints,
        )

    def _fit(self) -> None:
        form = QFormLayout()
        self._section("样本").addLayout(form)
        self._field(form, "x", "自变量 x", "用逗号分隔样本")
        self._field(form, "y", "观测值 y", "与 x 一一对应")
        self._field(form, "weights", "权重", "可选，留空表示等权")
        form = QFormLayout()
        self._section("拟合公式").addLayout(form)
        self._field(form, "formula", "y =", "输入表达式或从组件库选取")
        self._table("变量", ["名称", "初值", "下界", "上界"], self.sheet.variables)

    def _dynamic(self) -> None:
        form = QFormLayout()
        self._section("状态空间").addLayout(form)
        self._field(form, "a", "状态矩阵 A", "列用逗号，行用分号分隔")
        for key, caption in (
            ("b", "输入 B"),
            ("c", "输出 C"),
            ("x0", "初态 x₀"),
            ("output_bias", "输出偏置"),
        ):
            self._field(form, key, caption)
        form = QFormLayout()
        self._section("控制器").addLayout(form)
        choice = QComboBox()
        choice.addItems([spec[0] for spec in CONTROLLERS.values()])
        name, caption, _ = CONTROLLERS[self.sheet.fields["mode"]]
        choice.setCurrentText(name)
        choice.currentTextChanged.connect(self.apply_task)
        form.addRow("控制方式", choice)
        self._field(form, "parameters", caption)
        self._field(form, "limits", "输入范围", "下限, 上限")
        self._field(form, "target", "目标值")
        form = QFormLayout()
        self._section("时域").addLayout(form)
        self._field(form, "dt", "采样周期 (s)")
        self._field(form, "steps", "步数")

    def _render(self, focus: str = "") -> None:
        self.fields.clear()
        self.tables.clear()
        self._sections.clear()
        content = QWidget()
        content.setObjectName("taskSheet")
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(0, 0, 7, 0)
        self._layout.setSpacing(4)
        if self.sheet.kind == "fit":
            self._fit()
        elif self.sheet.kind == "dynamic":
            self._dynamic()
        else:
            self._optimization()
        self._layout.addStretch()
        old = self.area.takeWidget()
        if old:
            old.deleteLater()
        self.area.setWidget(content)
        self._preview()
        if focus:
            self.area.ensureWidgetVisible(self._sections[focus])
            if focus in self.tables:
                self.tables[focus].setFocus()
