"""General purpose data workspace. A preview only becomes durable on acceptance."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    Qt,
    Signal,
)
from PySide6.QtGui import QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.core.book import Dataset, family
from mathagent.services.tables import (
    MAX_CELLS,
    Options,
    mapped,
    members,
    missing,
    profile,
    read_table,
    scalar,
    transform,
)

if TYPE_CHECKING:
    from mathagent.app.documents import Documents

Index = QModelIndex | QPersistentModelIndex


ROOT = QModelIndex()


class Grid(QAbstractTableModel):
    edited = Signal(int, int, str)
    table: Dataset | None = None

    def rowCount(self, parent: Index = ROOT) -> int:
        return len(self.table.rows) if self.table and not parent.isValid() else 0

    def columnCount(self, parent: Index = ROOT) -> int:
        return len(self.table.columns) if self.table and not parent.isValid() else 0

    def data(self, index: Index, role: int = 0) -> Any:
        if self.table and index.isValid() and role in (0, 2, 3):
            return self.table.rows[index.row()][index.column()]
        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0) -> Any:
        if self.table and role == 0 and orientation == Qt.Orientation.Horizontal:
            return self.table.columns[section]
        return super().headerData(section, orientation, role)

    def flags(self, index: Index) -> Qt.ItemFlag:
        return super().flags(index) | Qt.ItemFlag.ItemIsEditable

    def setData(self, index: Index, value: Any, role: int = 2) -> bool:
        if role != 2 or not index.isValid() or not self.table:
            return False
        if str(value) != self.data(index):
            self.edited.emit(index.row(), index.column(), str(value))
        return True


def choices(*items: str) -> QComboBox:
    box = QComboBox()
    box.addItems(list(items))
    box.setMinimumContentsLength(5)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    return box


class DataView(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.docs: Documents
        self.jobs = WorkbenchJobs(self)
        self.stats = WorkbenchJobs(self)
        self.source: Path | str | None = None
        self.pending = False
        self.modified = False
        self._after_edit: Callable[[], None] | None = None
        self._editing = False
        self._preview = Grid(self)
        self.listing = QListWidget()
        self.listing.setMinimumWidth(145)
        self.listing.setMaximumWidth(210)
        self.listing.currentRowChanged.connect(self.pick)
        self.grid = QTableView()
        self.grid.setAlternatingRowColors(True)
        self.grid.setObjectName("dataGrid")
        self.grid.setModel(self._preview)
        self.grid.horizontalHeader().sectionDoubleClicked.connect(self.rename)
        self.grid.horizontalHeader().sectionClicked.connect(self.describe)
        self.grid.horizontalHeader().setDefaultSectionSize(130)
        self.grid.verticalHeader().setDefaultSectionSize(29)
        self._preview.edited.connect(self.edit)
        root = QVBoxLayout(self)
        tools = QHBoxLayout()
        self._commands: list[QPushButton] = []
        root.addLayout(tools)
        for title, fn in [
            ("打开文件…", self.open),
            ("粘贴", self.paste),
            ("新建表", self.manual),
            ("＋ 行", self.add_row),
            ("＋ 列", self.add_col),
        ]:
            b = QPushButton(title)
            self._commands.append(b)
            tools.addWidget(b)
            b.clicked.connect(fn)
        tools.addStretch()
        self.info = QLabel()
        tools.addWidget(self.info)
        self.save = QPushButton("保存数据集")
        self.save.clicked.connect(self.accept)
        self.save.setObjectName("taskAction")
        tools.addWidget(self.save)
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self.abort)
        tools.addWidget(self.cancel)
        self.options = QWidget()
        form = QHBoxLayout(self.options)
        form.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.options)
        self.member = choices()
        self.header = QCheckBox("首行列名")
        self.header.setChecked(True)
        self.encoding = choices("UTF-8", "GBK", "UTF-16")
        self.sep = choices("自动分隔", "逗号", "制表符", "分号", "空格", "竖线")
        self.sep.setEditable(True)
        self.sep.setMinimumContentsLength(10)
        self.sep.setAccessibleName("分隔符")
        self.sep.setToolTip("选择常见分隔符，也可以输入单个字符")
        self.skip = QSpinBox()
        self.skip.setRange(0, 10000000)
        self.skip.setPrefix("跳过 ")
        self.skip.setSuffix(" 行")
        self.region = QLineEdit()
        self.region.setPlaceholderText("范围  B2:F20")
        self.region.setToolTip("按原表行列选择范围，例如 B2:F20。留空读取整表")
        load = QPushButton("重新预览")
        load.clicked.connect(self.preview)
        for widget in (
            self.member,
            self.header,
            self.encoding,
            self.sep,
            self.skip,
            self.region,
            load,
        ):
            form.addWidget(widget)
        body = QHBoxLayout()
        root.addLayout(body, 1)
        left = QVBoxLayout()
        left.addWidget(QLabel("工程数据  /  版本"))
        left.addWidget(self.listing)
        self.links = QLabel()
        self.links.setWordWrap(True)
        self.links.setMaximumWidth(200)
        left.addWidget(self.links)
        body.addLayout(left)
        middle = QVBoxLayout()
        self.caption = QLabel("数据预览")
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        middle.addWidget(self.caption)
        middle.addWidget(self.grid, 1)
        self.blank = QLabel(
            "导入观测数据或录入新表\n\n支持 Excel、CSV、TSV、TXT、JSON 和 MAT"
            "\n也可以复制表格后选择「粘贴」\n\n先预览，再选择模型需要的列。"
        )
        self.blank.setAlignment(Qt.AlignmentFlag.AlignCenter)
        middle.addWidget(self.blank, 1)
        body.addLayout(middle, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(290)
        scroll.setMaximumWidth(325)
        side = QWidget()
        scroll.setWidget(side)
        right = QVBoxLayout()
        right.addWidget(scroll, 1)
        body.addLayout(right)
        panel = QVBoxLayout(side)
        panel.addWidget(QLabel("列分析"))
        self.column = choices()
        self.column.activated.connect(self.describe)
        panel.addWidget(self.column)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        panel.addWidget(self.summary)
        self.chart = QLabel()
        self.chart.setMaximumHeight(55)
        self.chart.setToolTip("按原行序显示有效数值，保留首尾和分段极值，最多绘制 500 点")
        panel.addWidget(self.chart)
        clean = QHBoxLayout()
        self.action = choices("数值", "文本", "跳过缺失行", "填充缺失")
        self.clean = QPushButton("检查 / 处理")
        self.clean.clicked.connect(self.process)
        clean.addWidget(self.action)
        clean.addWidget(self.clean)
        panel.addLayout(clean)
        panel.addSpacing(12)
        panel.addWidget(QLabel("用于建模"))
        self.target = choices("曲线拟合", "线性规划", "动态仿真 · PID")
        self.target.activated.connect(self.form)
        panel.addWidget(self.target)
        self.fields = QFormLayout()
        panel.addLayout(self.fields)
        self.new = QPushButton("从数据新建模型")
        self.new.clicked.connect(lambda: self.bind(False))
        self.update_model = QPushButton("更新所选模型…")
        self.update_model.clicked.connect(lambda: self.bind(True))
        actions = QVBoxLayout()
        # Keep the default assistant position clear of the bottom two actions.
        actions.setContentsMargins(0, 0, 52, 0)
        actions.addWidget(self.new)
        actions.addWidget(self.update_model)
        right.addLayout(actions)
        panel.addStretch()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.status)
        self.jobs.failed.connect(self.failure)
        self.stats.failed.connect(self.status.setText)
        self.jobs.busyChanged.connect(self.busy)
        self.display(None)

    def busy(self, busy: bool) -> None:
        self.cancel.setVisible(busy or self.pending)
        for item in (
            *self._commands,
            self.options,
            self.grid,
            self.listing,
            self.new,
            self.save,
            self.update_model,
            self.clean,
        ):
            item.setEnabled(not busy)
        if busy:
            self.status.setText("正在校验数据…")
        else:
            self._actions()

    def failure(self, error: str) -> None:
        self._after_edit = None
        self._editing = False
        self.status.setText(error)

    def ready(self, resume: Callable[[], None] | None = None) -> bool:
        """Commit the active cell before deciding whether to save, close or switch."""
        focus = QApplication.focusWidget()
        if focus and self.grid.viewport().isAncestorOf(focus):
            self.grid.setFocus()
        if not self.jobs.is_busy:
            return True
        if resume and self._editing:
            self._after_edit = resume
            self.status.setText("正在校验最后一次编辑，完成后继续…")
        else:
            self.docs.error("数据正在校验，请等待完成或先取消。")
        return False

    def prepare_save(self, resume: Callable[[], None] | None = None) -> bool:
        if not self.ready(resume):
            return False
        if self.modified and self._preview.table is not None:
            self.persist(self._prepared(self._preview.table))
        return True

    def _prepared(self, table: Dataset) -> Dataset:
        """Exclude only unused starter rows. Never change a file or an existing version."""
        if self.pending and self.source is None and len(table.rows) <= 5:
            end = len(table.rows)
            while end > 1 and not any(table.rows[end - 1]):
                end -= 1
            if end < len(table.rows):
                return replace(table, rows=table.rows[:end])
        return table

    def _can_replace(self) -> bool:
        if not self.ready():
            return False
        if not self.modified:
            return True
        answer = QMessageBox.question(
            self,
            "保留表格修改？",
            "当前表格尚未加入工程，是否保留修改？",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        return answer == QMessageBox.StandardButton.Discard or (
            answer == QMessageBox.StandardButton.Save and self.prepare_save()
        )

    def reset(self) -> None:
        self._after_edit = None
        self._editing = False
        self.jobs.cancel()
        self.stats.cancel()
        self.source = None
        self.pending = False
        self.display(None)
        self.refresh()

    def refresh(self) -> None:
        book = self.docs.book
        t = self._preview.table
        with QSignalBlocker(self.listing):
            self.listing.clear()
            for i, d in enumerate(book.datasets):
                self.listing.addItem(f"{d.name}   ·   v{d.version}")
                self.listing.item(i).setToolTip(d.note)
                if t is d:
                    self.listing.setCurrentRow(i)
        if not t and book.datasets:
            self.listing.setCurrentRow(len(book.datasets) - 1)
            return
        active = book.current
        linked = [f"{m.name}  v{m.version}" for m in book.models if t and m.dataset == t.key]
        self.links.setText("关联模型\n" + "\n".join(linked) if linked else "")
        self._actions()
        self.update_model.setText(f"更新 {active.name[:10]}…" if active else "请先选择模型")
        self.update_model.setToolTip(f"更新模型「{active.name}」" if active else "")
        if active and t and active.dataset == t.key and active.mapping:
            self.target.setCurrentIndex(["fit", "linear", "dynamic"].index(active.mapping["kind"]))
            self.form()

    def _actions(self) -> None:
        t = self._preview.table
        available = bool(t and not self.jobs.is_busy)
        self.new.setEnabled(available and not self.pending)
        self.update_model.setEnabled(
            available and not self.pending and self.docs.book.current is not None
        )
        for box in (self.column, self.action, self.target):
            box.setEnabled(available)
        self.clean.setEnabled(available)
        for button in self._commands[-2:]:
            button.setEnabled(available)

    def pick(self, index: int) -> None:
        if index >= 0:
            if not self._can_replace():
                self.refresh()
                return
            self.source = None
            self.display(self.docs.book.datasets[index])

    def display(self, t: Dataset | None, pending: bool = False, *, modified: bool = False) -> None:
        self.pending = pending
        if self.modified != modified:
            self.modified = modified
            window = self.docs.w
            window._project_label.setText(
                window._project_name + ("  •" if modified or self.docs.dirty else "")
            )
        self.options.setVisible(pending and self.source is not None)
        self.save.setVisible(pending)
        self.cancel.setVisible(pending)
        self.blank.setVisible(not t)
        self.grid.setVisible(bool(t))
        self._preview.beginResetModel()
        self._preview.table = t
        self._preview.endResetModel()
        self.column.clear()
        self.info.setText(f"{len(t.rows)} 行 × {len(t.columns)} 列" if t else "")
        name = (
            self.caption.fontMetrics().elidedText(t.name, Qt.TextElideMode.ElideMiddle, 320)
            if t
            else ""
        )
        self.caption.setToolTip(t.name if t else "")
        self.caption.setText(
            (f"{name}   /   " + ("待保存" if pending else f"版本 {t.version}")) if t else "数据预览"
        )
        self.status.setText("双击单元格编辑，双击表头改名。每次修改会生成新版本。" if t else "")
        if pending:
            self.status.setText(
                "已修改。按 Ctrl+S 保存到工程，或选择「保存数据集」命名。"
                if modified
                else "预览中。确认列名和范围后，选择「保存数据集」加入工程。"
            )
            if self.source is None:
                self.status.setText(
                    "双击单元格录入，双击表头改名。Ctrl+S 保存时跳过末尾未用的预留空行。"
                )
        self.summary.setText("选择一列查看统计和趋势")
        self.chart.clear()
        self.stats.cancel()
        if t:
            self.column.addItems(list(t.columns))
            self.describe(0)
        self.form()
        if hasattr(self, "docs"):
            self.refresh()
        else:
            self._actions()

    def abort(self) -> None:
        self._after_edit = None
        self._editing = False
        if self.jobs.cancel():
            self.status.setText("已停止校验，原表格保留")
            return
        if not self._can_replace():
            return
        self.source = None
        self.display(None)
        self.status.setText("已取消，原数据未变更")

    def open(self) -> None:
        file = QFileDialog.getOpenFileName(
            self, "选择数据文件", "", "数据文件 (*.xlsx *.csv *.tsv *.txt *.json *.mat)"
        )[0]
        if file:
            self.start(Path(file))

    def paste(self) -> None:
        self.start(QApplication.clipboard().text())

    def start(self, source: Path | str) -> None:
        if not self._can_replace():
            return
        self.source = source
        ext = source.suffix.lower() if isinstance(source, Path) else ""
        self.sep.setVisible(ext in (".csv", ".tsv", ".txt", ""))
        self.encoding.setVisible(isinstance(source, Path) and ext not in (".xlsx", ".mat"))
        self.header.setVisible(ext != ".mat")
        self.member.clear()
        self.member.hide()
        self.options.show()
        self.region.clear()
        self.skip.setValue(0)
        if isinstance(source, Path) and source.suffix.lower() in (".xlsx", ".mat"):

            def select(names: list[str]) -> None:
                self.member.addItems(names)
                self.member.show()
                self._read_source()

            self.jobs.start(lambda _: members(source), select)
        else:
            self._read_source()

    def preview(self) -> None:
        source = self.source
        if source is not None and self._can_replace():
            self.source = source
            self._read_source()

    def _read_source(self) -> None:
        source = self.source
        if source is None:
            return
        sep = {"自动分隔": "", "逗号": ",", "制表符": "\t", "分号": ";", "空格": " ", "竖线": "|"}
        opt = Options(
            ["utf-8-sig", "gbk", "utf-16"][self.encoding.currentIndex()],
            sep.get(self.sep.currentText(), self.sep.currentText()),
            self.header.isChecked(),
            self.skip.value(),
            self.region.text().strip(),
            self.member.currentText(),
        )
        self.jobs.start(lambda stop: read_table(source, opt, stop), lambda t: self.display(t, True))

    def manual(self) -> None:
        if not self._can_replace():
            return
        self.source = None
        names = {d.name for d in self.docs.book.datasets}
        name = "新数据"
        i = 1
        while name in names:
            i += 1
            name = f"新数据 {i}"
        self.display(Dataset(name, ("x", "y"), (("", ""),) * 5, note="手动输入"), True)

    def accept(self) -> None:
        t = self._preview.table
        if not t or not self.pending:
            return
        name, ok = QInputDialog.getText(self, "保存数据集", "数据集名称", text=t.name)
        if not ok:
            return
        if not name.strip():
            self.status.setText("请输入数据集名称")
            return
        t = self._prepared(t)
        if name.strip() == t.name or len(t.rows) * len(t.columns) <= 5000:
            self.persist(t if name.strip() == t.name else replace(t, name=name.strip()))
        else:
            self._editing = True
            self.jobs.start(lambda _: replace(t, name=name.strip()), self.persist)

    def persist(self, t: Dataset) -> None:
        self.source = None
        self.docs.book.datasets.append(t)
        self.docs.mark()
        self.display(t)
        self.status.setText(
            f"已新增 v{t.version}。关联模型沿用原版本，选择「更新」才会更改。Ctrl+S 保存工程。"
        )
        self._finish_edit()

    def _finish_edit(self) -> None:
        self._editing = False
        resume, self._after_edit = self._after_edit, None
        if resume:
            resume()

    def _edit_table(self, work: Callable[[int], Dataset]) -> None:
        t = self._preview.table
        if not t or self.jobs.is_busy:
            return
        version = t.version if self.pending else self.docs.book.data(t.key).version + 1

        self._editing = True
        self.jobs.start(lambda _: work(version), self.change)

    def change(self, t: Dataset) -> None:
        index = self.grid.currentIndex()
        column = self.column.currentIndex()
        focused = self.grid.hasFocus()
        if self.pending:
            self.display(t, True, modified=True)
            self._finish_edit()
        else:
            self.persist(t)
        if index.isValid() and index.row() < len(t.rows) and index.column() < len(t.columns):
            self.grid.setCurrentIndex(self._preview.index(index.row(), index.column()))
            if focused:
                self.grid.setFocus()
        if 0 < column < len(t.columns):
            self.describe(column)

    def edit(self, i: int, j: int, v: str) -> None:
        t = self._preview.table
        if t and t.rows[i][j] != v:
            row = t.rows[i]
            updated = (*row[:j], v, *row[j + 1 :])

            def update(version: int) -> Dataset:
                if t.types and t.types[j] == "数值" and not missing(v):
                    scalar(v, t.columns[j], i + 1)
                return replace(
                    t,
                    version=version,
                    rows=(*t.rows[:i], updated, *t.rows[i + 1 :]),
                    note=f"编辑第 {i+1} 行 {t.columns[j]}",
                )

            self._edit_table(update)

    def rename(self, j: int) -> None:
        t = self._preview.table
        if t:
            name, ok = QInputDialog.getText(self, "列名", "新名称", text=t.columns[j])
            if ok and name.strip() != t.columns[j]:
                self._edit_table(
                    lambda version: replace(
                        t,
                        version=version,
                        columns=(*t.columns[:j], name.strip(), *t.columns[j + 1 :]),
                        note="修改列名",
                    ),
                )

    def add_row(self) -> None:
        t = self._preview.table
        if t:
            if (len(t.rows) + 1) * len(t.columns) > MAX_CELLS:
                self.status.setText("单表限 400 万单元格")
                return
            self._edit_table(
                lambda version: replace(
                    t, version=version, rows=(*t.rows, ("",) * len(t.columns)), note="新增行"
                ),
            )

    def add_col(self) -> None:
        t = self._preview.table
        if t:
            if len(t.columns) >= 4096 or len(t.rows) * (len(t.columns) + 1) > MAX_CELLS:
                self.status.setText("单表限 4096 列、400 万单元格")
                return
            name, ok = QInputDialog.getText(self, "新增列", "列名")
            if ok:
                self._edit_table(
                    lambda version: replace(
                        t,
                        version=version,
                        columns=(*t.columns, name.strip()),
                        types=(*t.types, "自动") if t.types else (),
                        rows=tuple((*r, "") for r in t.rows),
                        note="新增列",
                    ),
                )

    def describe(self, j: int) -> None:
        t = self._preview.table
        if not t or j < 0:
            return
        self.column.setCurrentIndex(j)

        def show(result: tuple[str, list[float]]) -> None:
            text, data = result
            self.summary.setText((t.types[j] if t.types else "自动") + "   " + text)
            ratio = self.devicePixelRatioF()
            image = QPixmap(round(235 * ratio), round(54 * ratio))
            image.setDevicePixelRatio(ratio)
            image.fill(Qt.GlobalColor.transparent)
            if len(data) > 1:
                scale = max(map(abs, data)) or 1
                low, high = min(data) / scale, max(data) / scale
                pen = QPainter(image)
                pen.setRenderHint(QPainter.RenderHint.Antialiasing)
                pen.setPen(QPen(self.palette().highlight().color(), 1.7))
                x, y = 0, 0
                for i, v in enumerate(data):
                    a, b = (
                        int(233 * i / (len(data) - 1)),
                        int(51 - 48 * (v / scale - low) / (high - low or 1)),
                    )
                    if i:
                        pen.drawLine(x, y, a, b)
                    x, y = a, b
                pen.end()
            self.chart.setPixmap(image)

        self.stats.start(lambda stop: profile(t, j, stop), show)

    def process(self) -> None:
        t = self._preview.table
        if not t:
            return
        j = self.column.currentIndex()
        action = self.action.currentText()
        value = ""
        if action == "填充缺失":
            value, ok = QInputDialog.getText(self, "填充缺失", "替换为")
            if not ok or not value:
                return

        def done(table: Dataset) -> None:
            self.status.setText("未应用处理，原表格保留。")
            if (
                QMessageBox.question(self, "确认处理", table.note + "\n保存此修改？")
                == QMessageBox.StandardButton.Yes
            ):
                self.change(table)

        version = t.version if self.pending else self.docs.book.data(t.key).version + 1

        def clean(stop: Callable[[], bool]) -> Dataset:
            return transform(t, j, action, value, stop, version=version)

        self.jobs.start(clean, done)

    def form(self) -> None:
        while self.fields.rowCount():
            self.fields.removeRow(0)
        self.controls: dict[str, QComboBox | QLineEdit] = {}
        t = self._preview.table
        if not t:
            return
        model = self.docs.book.current
        prior = model.mapping if model and model.dataset == t.key else {}
        self.kind = ["fit", "linear", "dynamic"][self.target.currentIndex()]

        def field(key: str, title: str, position: int = -1) -> None:
            box = choices("", *t.columns)
            if key in prior:
                box.setCurrentIndex(max(0, box.findText(prior[key])))
            elif key.casefold() in [x.casefold() for x in t.columns]:
                box.setCurrentIndex([x.casefold() for x in t.columns].index(key.casefold()) + 1)
            elif position < len(t.columns):
                box.setCurrentIndex(position + 1)
            self.controls[key] = box
            self.fields.addRow(title, box)

        if self.kind == "fit":
            field("x", "自变量 x", 0)
            field("y", "观测值 y", 1)
            field("weights", "权重（可选）")
            self.fields.addRow(QLabel("新建默认拟合 y = a·x + b"))
        elif self.kind == "dynamic":
            for i, key in enumerate(("Kp", "Ki", "Kd")):
                field(key, key, i)
            row = QLineEdit(prior.get("row", "1"))
            self.controls["row"] = row
            self.fields.addRow("参数行", row)
            self.fields.addRow(QLabel("新建使用一阶示例对象"))
        else:
            direction = choices("max", "min")
            direction.setCurrentText(prior.get("direction", "max"))
            self.controls["direction"] = direction
            self.fields.addRow("优化方向", direction)
            field("names", "变量名", 0)
            field("objective", "目标系数", 1)
            field("lower", "下界")
            field("upper", "上界")
            self.fields.addRow(QLabel("边界留空表示该侧无界"))
            self.constraints: list[str] = []

            def add() -> None:
                key = f"c{len(self.constraints)+1}"
                self.constraints.append(key)
                field(key, "约束 " + key)
                sense = choices("<=", ">=", "=")
                sense.setCurrentText(prior.get(key + "_sense", "<="))
                self.controls[key + "_sense"] = sense
                rhs = QLineEdit(prior.get(key + "_rhs", ""))
                rhs.setPlaceholderText("右端值")
                self.controls[key + "_rhs"] = rhs
                self.fields.addRow(sense, rhs)

            more = QPushButton("＋ 约束列")
            self.fields.addRow(more)
            more.clicked.connect(add)
            for _ in json.loads(prior.get("constraints", '["c1"]')):
                add()

    def bind(self, update: bool) -> None:
        t = self._preview.table
        book = self.docs.book
        model = book.current if update else None
        if not t or self.pending or (update and not model):
            return
        link = {
            k: (c.currentText() if isinstance(c, QComboBox) else c.text())
            for k, c in self.controls.items()
        }
        link["kind"] = self.kind
        if self.kind == "linear":
            link["constraints"] = json.dumps(self.constraints)
        if model and family(model.source) != self.kind:
            self.status.setText("当前模型类型不匹配，请选择匹配的模型或新建。")
            return
        revision = model.revision if model else 0
        source = model.source if model else ""

        def done(result: str) -> None:
            if self.docs.book is not book or (
                model and (model is not book.current or model.revision != revision)
            ):
                self.status.setText("模型已切换或修改，请重新映射")
                return
            if model:
                self.status.setText("未应用映射，原模型保留。")
                if (
                    QMessageBox.question(
                        self,
                        "更新模型",
                        f"将「{model.name}」的映射字段更新为「{t.name}」v{t.version}？历史运行不变。",
                    )
                    != QMessageBox.StandardButton.Yes
                ):
                    return
                before = replace(model)
                model.edit(result)
                model.revision = before.revision + 1
                target = model
            else:
                target = book.add(result)
            target.dataset, target.version, target.mapping = t.key, t.version, link
            if model:
                self.docs.remember_change(before, target)
            self.docs.refresh()
            self.docs.mark()
            self.docs.select(target.key)

        self.jobs.start(lambda _: mapped(t, link, source), done)
