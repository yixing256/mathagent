"""Task-based offline handbook, template browser and paired run review."""

from __future__ import annotations

import tomllib
from html import escape
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import handbook as T
from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.core.book import family
from mathagent.core.contracts import RunRecord
from mathagent.core.dynamic_types import TimeResponse
from mathagent.services.model_codec import decode_solution
from mathagent.services.model_script import EXAMPLES
from mathagent.services.solve_feedback import status_label
from mathagent.viz.time_response import TimeResponseChart

if TYPE_CHECKING:
    from mathagent.app.workspace_window import WorkspaceWindow

_EXAMPLES = {family(source): (name, source) for name, source in EXAMPLES.items()}


class Library(QWidget):
    def __init__(self, w: WorkspaceWindow, guide: bool = False) -> None:
        super().__init__()
        self.w = w
        self.topics = T.GUIDE if guide else T.LESSONS
        layout = QHBoxLayout(self)
        index = QVBoxLayout()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(T.SEARCH)
        self.search.setAccessibleName(T.SEARCH)
        index.addWidget(self.search)
        self.listing = QListWidget()
        self.listing.setFixedWidth(224)
        index.addWidget(self.listing)
        layout.addLayout(index)
        body = QVBoxLayout()
        body.setContentsMargins(22, 18, 30, 15)
        layout.addLayout(body, 1)
        label = T.GUIDE_TITLE if guide else T.TEMPLATE_TITLE
        self.listing.setAccessibleName(label)
        heading = QLabel(label)
        heading.setObjectName("sheetHint")
        body.addWidget(heading)
        self.text = QTextBrowser()
        self.text.setObjectName("conversation")
        body.addWidget(self.text)
        tools = QHBoxLayout()
        body.addLayout(tools)
        self.go = QPushButton()
        self.go.setObjectName("taskAction")
        self.go.clicked.connect(self.apply)
        tools.addWidget(self.go)
        if not guide:
            tools.addWidget(self.personal())
        tools.addStretch()
        self.listing.addItems([topic.title for topic in self.topics])
        self.listing.currentRowChanged.connect(self.describe)
        self.listing.setCurrentRow(0)
        self.search.textChanged.connect(self.filter_topics)
        self.search.returnPressed.connect(self.listing.setFocus)

    def personal(self) -> QPushButton:
        button = QPushButton(T.TEMPLATES)
        button.clicked.connect(self.show_menu)
        return button

    def show_menu(self) -> None:
        self.w._switch_pane("studio")
        self.w._studio.templates.showMenu()

    def filter_topics(self, query: str) -> None:
        visible = []
        for row, topic in enumerate(self.topics):
            match = topic.matches(query)
            self.listing.item(row).setHidden(not match)
            if match:
                visible.append(row)
        if not query.strip():
            self.listing.setCurrentRow(0)
        elif self.listing.currentRow() not in visible:
            self.listing.setCurrentRow(visible[0] if visible else -1)

    def describe(self, row: int) -> None:
        self.go.setVisible(row >= 0)
        if row < 0:
            self.text.setPlainText(T.NO_MATCH)
            return
        topic = self.topics[row]
        steps = "".join(
            f"<p><b>{i:02}</b>　{escape(step)}</p>" for i, step in enumerate(topic.steps, 1)
        )
        self.text.setHtml(
            f"<h2>{escape(topic.title)}</h2><p>{escape(topic.goal)}</p><br>{steps}"
            f"<br><p><b>{T.TIP}</b>　{escape(topic.tip)}</p>"
        )
        self.text.verticalScrollBar().setValue(0)
        self.go.setText(topic.action)

    def apply(self) -> None:
        row = self.listing.currentRow()
        if row < 0:
            return
        topic = self.topics[row]
        if topic.pane:
            self.w._switch_pane(topic.pane)
            return
        name, source = _EXAMPLES[topic.example]
        self.w._switch_pane("studio")
        self.w._studio.load(source, name)
        self.w._studio._show_builder()


def entries(record: RunRecord) -> tuple[dict[str, Any], TimeResponse | None]:
    snap = record.input_snapshot or {}
    items: dict[str, Any] = {
        "运行状态": status_label(record.status),
        "数据版本": snap.get("data_version") or "" "无",
    }
    for k, v in tomllib.loads(str(snap.get("draft", ""))).items():
        items["输入 · " + k] = v
    if record.solution is None:
        return items, None
    solution = decode_solution(record.solution)
    items["求解状态"] = status_label(solution.solve_status)
    if isinstance(solution, TimeResponse):
        items.update(solution.scores)
        return items, solution
    for field in ("rss", "objective", "values", "parameters"):
        value = getattr(solution, field, None)
        if isinstance(value, dict):
            items.update({"结果 · " + key: v for key, v in value.items()})
        elif value is not None:
            items[field] = value
    return items, None


def compare(
    a: RunRecord, b: RunRecord
) -> tuple[list[list[str]], TimeResponse | None, TimeResponse | None]:
    left, right = a.input_snapshot or {}, b.input_snapshot or {}
    if (
        not left.get("model_id")
        or left["model_id"] != right.get("model_id")
        or a.run_id == b.run_id
    ):
        raise ValueError("请选择同一模型的两次不同运行")
    x, u = entries(a)
    y, v = entries(b)
    compatible = left.get("extra") == right.get("extra") and a.problem.get("kind") == b.problem.get(
        "kind"
    )
    rows = []
    for key in dict.fromkeys([*x, *y]):
        p, q = x.get(key), y.get(key)
        diff = "—"
        if (
            compatible
            and isinstance(p, int | float)
            and isinstance(q, int | float)
            and key != "数据版本"
        ):
            diff = f"{q-p:+.7g}"
        elif p != q:
            diff = "已变化" if compatible else "单位或类型不同"
        rows.append([key, str(p) if p is not None else "—", str(q) if q is not None else "—", diff])
    return rows, u, v


class Compare(QWidget):
    def __init__(self, w: WorkspaceWindow) -> None:
        super().__init__()
        self.w = w
        self.jobs = WorkbenchJobs(self)
        root = QVBoxLayout(self)
        line = QHBoxLayout()
        root.addLayout(line)
        self.owner, self.a, self.b = QComboBox(), QComboBox(), QComboBox()
        for name, box in zip(("模型", "基准", "对照"), (self.owner, self.a, self.b), strict=True):
            line.addWidget(QLabel(name))
            line.addWidget(box, 1)
        self.owner.activated.connect(self.populate)
        self.a.activated.connect(self.show_diff)
        self.b.activated.connect(self.show_diff)
        self.note = QLabel()
        self.jobs.failed.connect(self.note.setText)
        root.addWidget(self.note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["字段", "基准", "对照", "对照 − 基准"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.chart = TimeResponseChart()
        root.addWidget(self.table, 1)
        root.addWidget(self.chart, 1)

    def refresh(self) -> None:
        docs = self.w.docs
        self.owner.clear()
        for m in docs.book.models:
            self.owner.addItem(m.name, m.key)
        self.owner.setCurrentIndex(self.owner.findData(docs.book.active))
        self.populate()

    def populate(self) -> None:
        for box in (self.a, self.b):
            box.clear()
            for key, rid, stamp in self.w.docs.history:
                if key == self.owner.currentData():
                    box.addItem(f"运行 {box.count()+1:02}  {stamp[:16].replace('T',' ')}", rid)
        self.b.setCurrentIndex(self.b.count() - 1)
        self.show_diff()

    def show_diff(self) -> None:
        self.jobs.cancel()
        self.chart.hide()
        self.table.setRowCount(0)
        a, b = self.a.currentData(), self.b.currentData()
        store = self.w._store
        if not store or not a or not b or a == b:
            self.note.setText("先为同一模型运行两次，再选择不同的基准与对照。")
            return
        self.note.setText("正在读取两次运行…")

        def show(result: tuple[list[list[str]], TimeResponse | None, TimeResponse | None]) -> None:
            rows, base, other = result
            self.note.setText("差值以原始单位显示。— 表示缺失或不适用。")
            self.table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    item = QTableWidgetItem(value[:500])
                    self.table.setItem(i, j, item)
            if base and other:
                self.chart.set_theme(self.w._vm.theme)
                self.chart.set_response(other, base)
                self.chart.show()
                self.note.setText(
                    "实线为对照，虚线为基准。按各自的实际时间绘制，纵轴使用模型原单位。"
                )

        self.jobs.start(lambda _: compare(store.load_run(a), store.load_run(b)), show)
