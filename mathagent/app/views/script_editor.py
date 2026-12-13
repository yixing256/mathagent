"""Model document editor with native selection, undo, line numbers and syntax colour."""

from __future__ import annotations

import re
from collections.abc import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QSignalBlocker,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QShowEvent,
    QSyntaxHighlighter,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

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


class Contours(QWidget):
    """A family of swept cubic curves, drawn once on first entry."""

    def __init__(self) -> None:
        super().__init__()
        self.colors = tokens_for("dark")
        self.paths: list[QPainterPath] = []
        for i in range(43):
            t = i / 42
            path = QPainterPath(QPointF(45 + 66 * t, 216 + 69 * t))
            path.cubicTo(
                12 + 35 * t, 51 + 52 * t, 179 + 32 * t, -19 + 110 * t, 240 + 38 * t, 137 + 106 * t
            )
            path.cubicTo(
                298 + 19 * t, 285 + 110 * t, 437 + 49 * t, 365 - 67 * t, 459 - 32 * t, 190 - 101 * t
            )
            path.cubicTo(
                478 - 53 * t, 39 - 32 * t, 329 - 20 * t, 24 + 59 * t, 243 - 74 * t, 210 + 38 * t
            )
            path.cubicTo(
                163 - 55 * t, 383 - 20 * t, 69 + 65 * t, 336 - 30 * t, 45 + 66 * t, 216 + 69 * t
            )
            self.paths.append(path)
        self.reveal = QVariantAnimation(self)
        self.reveal.setDuration(740)
        self.reveal.setStartValue(0.0)
        self.reveal.setEndValue(1.0)
        self.reveal.setEasingCurve(QEasingCurve.Type.OutExpo)
        self.reveal.valueChanged.connect(lambda _: self.update())
        self._seen = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._seen and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self.reveal.start()
        self._seen = True

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        progress = (
            self.reveal.currentValue() if self.reveal.state() == self.reveal.State.Running else 1.0
        )
        painter.translate(self.width() * 0.5, self.height() * 0.5)
        scale = min(self.width() / 510, self.height() / 475, 1.65)
        painter.scale(scale, scale)
        painter.rotate(-24 + 9 * progress)
        painter.translate(-250, -188)
        gradient = QLinearGradient(39, 255, 452, 88)
        gradient.setColorAt(0, QColor(self.colors["ws_accent"]))
        gradient.setColorAt(0.48, QColor(self.colors["ws_trace"]))
        gradient.setColorAt(1, QColor(self.colors["ws_orbit"]))
        for i, path in enumerate(self.paths):
            painter.setOpacity(0.75 if i % 7 else 1.0)
            painter.setPen(QPen(gradient, 0.9 if i % 7 else 1.5))
            painter.drawPath(path.translated(0, (1 - progress) * (i - 21) * 2.5))
        painter.end()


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
        self.art = Contours()
        outer.addWidget(self.art, 10)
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
