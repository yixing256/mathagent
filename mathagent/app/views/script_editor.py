"""Model document editor with native selection, undo, line numbers and syntax colour."""

from __future__ import annotations

import re
from collections.abc import Callable

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPointF,
    QSignalBlocker,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QSyntaxHighlighter,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.views.orbit import Orbit
from mathagent.services.resources import Theme, tokens_for

STARTERS = {
    "linear": ("线性规划", "连续变量、目标和约束"),
    "integer": ("整数决策", "整数、二元和混合变量"),
    "nonlinear": ("非线性优化", "自定义函数和约束"),
    "fit": ("公式拟合", "公式、参数和样本数据"),
    "dynamic": ("动态仿真", "状态空间和反馈控制"),
}


def label(text: str, role: str = "sheetMeta") -> QLabel:
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(role)
    return item


def button(text: str, action: Callable[[], None], role: str = "studioAction") -> QPushButton:
    item = QPushButton(text)
    item.setCursor(Qt.CursorShape.PointingHandCursor)
    item.setObjectName(role)
    item.clicked.connect(action)
    return item


class FamilyMark(QWidget):
    def __init__(self, key: str) -> None:
        super().__init__()
        self.setFixedSize(34, 34)
        self.key = key
        self.colors = tokens_for("dark")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accents = ("ws_accent", "ws_trace", "ws_orbit", "ws_limit", "ws_accent")
        ink = QColor(self.colors[accents[list(STARTERS).index(self.key)]])
        pen = QPen(ink, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        path = QPainterPath()
        if self.key == "linear":
            painter.drawLine(5, 25, 27, 7)
            painter.drawLine(6, 10, 27, 24)
            painter.drawLine(10, 28, 10, 6)
        elif self.key == "integer":
            for i, height in enumerate((9, 18, 13, 23)):
                painter.drawRoundedRect(5 + 7 * i, 28 - height, 4, height, 1, 1)
        elif self.key == "nonlinear":
            path.moveTo(4, 8)
            path.cubicTo(10, 44, 24, -9, 30, 22)
        elif self.key == "fit":
            path.moveTo(4, 26)
            path.cubicTo(9, 9, 18, 20, 29, 5)
            for x, y in ((5, 16), (13, 22), (20, 9), (28, 16)):
                painter.drawEllipse(QPointF(x, y), 1.2, 1.2)
        else:
            path.moveTo(3, 18)
            path.lineTo(8, 18)
            path.lineTo(13, 5)
            path.lineTo(19, 29)
            path.lineTo(24, 13)
            path.lineTo(27, 18)
            path.lineTo(31, 18)
        painter.drawPath(path)
        painter.end()


class BlankSheet(QFrame):
    requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("blankSheet")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)
        group = QWidget()
        group.setMaximumWidth(368)
        layout = QVBoxLayout(group)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addStretch()
        layout.addWidget(label("新建模型", "startHeading"))
        layout.addSpacing(15)
        self.marks: list[FamilyMark] = []
        for key, (title, description) in STARTERS.items():
            action = QPushButton()
            action.setObjectName("newModel")
            action.setAccessibleName(title)
            action.setAccessibleDescription(description)
            action.setCursor(Qt.CursorShape.PointingHandCursor)
            action.setMinimumHeight(55)
            action.clicked.connect(lambda checked=False, k=key: self.requested.emit(k))
            line = QHBoxLayout(action)
            line.setContentsMargins(6, 3, 9, 3)
            mark = FamilyMark(key)
            self.marks.append(mark)
            line.addWidget(mark)
            line.addSpacing(5)
            text = QVBoxLayout()
            text.setSpacing(1)
            text.addWidget(label(title, "fieldTitle"))
            text.addWidget(label(description))
            line.addLayout(text)
            line.addStretch()
            layout.addWidget(action)
        layout.addSpacing(12)
        layout.addWidget(
            button("从空白源码开始", lambda: self.requested.emit(""), "taskAction"),
            0,
            Qt.AlignmentFlag.AlignLeft,
        )
        layout.addStretch()
        outer.addWidget(group, 5)
        self.art = Orbit()
        outer.addWidget(self.art, 11)
        outer.addStretch(1)

    def set_theme(self, colors: dict[str, str]) -> None:
        self.art.colors = colors
        self.art.update()
        for graphic in self.marks:
            graphic.colors = colors
            graphic.update()


class Highlighter(QSyntaxHighlighter):
    colors: dict[str, str]
    pattern = re.compile(
        r'(?P<ws_muted>\#.*)|(?P<ws_trace>"[^"]*"|\'[^\']*\')|(?P<ws_limit>[-+]?\b\d+(?:\.\d+)?)|(?P<ws_accent>[\w]+)'
    )

    def highlightBlock(self, text: str) -> None:
        if len(text) > 4000:
            return
        for match in self.pattern.finditer(text):
            key = match.lastgroup
            if key and key in self.colors:
                self.setFormat(match.start(), len(match.group()), QColor(self.colors[key]))


class Editor(QPlainTextEdit):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("scriptText")
        self.setAccessibleName("模型文档")
        self.setPlaceholderText("输入 TOML 模型，或在右侧描述问题")
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setViewportMargins(46, 8, 8, 8)
        self.numbers = Gutter(self)
        self.highlighter = Highlighter(self.document())
        self.highlighter.colors = tokens_for("dark")
        self.cursorPositionChanged.connect(self.numbers.update)
        self.updateRequest.connect(lambda *_: self.numbers.update())

    def set_theme(self, theme: Theme) -> None:
        self.highlighter.colors = tokens_for(theme)
        with QSignalBlocker(self):
            self.highlighter.rehighlight()

    def paint_numbers(self, painter: QPainter) -> None:
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        colors = self.highlighter.colors
        while block.isValid() and top < self.viewport().height():
            height = self.blockBoundingRect(block).height()
            key = "ws_accent" if block == self.textCursor().block() else "ws_muted"
            painter.setPen(QColor(colors.get(key, "gray")))
            painter.drawText(
                0,
                round(top),
                36,
                round(height),
                Qt.AlignmentFlag.AlignRight,
                str(block.blockNumber() + 1),
            )
            top += height
            block = block.next()

    def replace_text(self, text: str) -> None:
        cursor = self.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.setTextCursor(cursor)


class Gutter(QWidget):
    def __init__(self, editor: Editor) -> None:
        super().__init__(editor)
        self.editor = editor
        self.setFixedWidth(44)
        editor.viewport().installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            area = self.editor.viewport().geometry()
            self.setGeometry(0, area.top(), 44, area.height())
        return False

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        self.editor.paint_numbers(painter)
        painter.end()
