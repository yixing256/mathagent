"""可复用展示组件：卡片、KPI、状态标签、动态属性刷新。

样式全部来自 resources/qss/components.qss；本模块只设 objectName 与
布局管理器，❌ 不写内联 setStyleSheet（10-role-ui.md §2）。
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QInputMethodEvent, QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class ChatInput(QPlainTextEdit):
    """Use the same chat shortcuts in the studio drawer and the floating assistant."""

    submitted = Signal()
    _composing = False

    def inputMethodEvent(self, event: QInputMethodEvent) -> None:
        self._composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def event(self, event: QEvent) -> bool:
        # Keep the window's Ctrl+Enter action from running the underlying document.
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            super().keyPressEvent(event)
            return
        event.accept()
        if self._composing or self.isReadOnly() or event.isAutoRepeat():
            return
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers == Qt.KeyboardModifier.ShiftModifier:
            self.insertPlainText("\n")
        elif (
            modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier)
            and self.toPlainText().strip()
        ):
            self.submitted.emit()


def repolish(widget: QWidget) -> None:
    """动态属性（state / invalid / checked）变化后重刷样式。"""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    # QTableWidget / QTreeWidget 等 QAbstractItemView 自带 update(index) 重载，
    # 会遮蔽 QWidget.update()；显式走基类未绑定调用，避免 TypeError。
    QWidget.update(widget)


def set_property(widget: QWidget, name: str, value: object) -> None:
    widget.setProperty(name, value)
    repolish(widget)


def make_card(title: str, hint: str = "") -> tuple[QFrame, QVBoxLayout]:
    """返回卡片容器与内容布局；顶部 3px 渐变条复刻 Web 版 card::before。"""
    frame = QFrame()
    frame.setObjectName("card")
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    outer = QVBoxLayout(frame)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)

    accent = QFrame()
    accent.setObjectName("cardAccent")
    accent.setFixedHeight(3)
    outer.addWidget(accent)

    body = QWidget()
    body.setObjectName("cardBody")
    layout = QVBoxLayout(body)
    layout.setContentsMargins(17, 13, 17, 17)
    layout.setSpacing(8)

    label = QLabel(title)
    label.setObjectName("cardTitle")
    layout.addWidget(label)
    if hint:
        note = QLabel(hint)
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)
    outer.addWidget(body, 1)
    return frame, layout


def section_title(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("sectionTitle")
    return label


def kpi_card(value: str, caption: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("kpiCard")
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(2)
    number = QLabel(value)
    number.setObjectName("kpiValue")
    number.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    caption_label = QLabel(caption)
    caption_label.setObjectName("kpiLabel")
    layout.addWidget(number)
    layout.addWidget(caption_label)
    return frame


def status_pill(text: str, state: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("statusPill")
    if state:
        label.setProperty("state", state)
    return label


def hint_row(label: str, widget: QWidget) -> QWidget:
    """左标签 + 右控件的表单行（布局用 QHBoxLayout，不用 QSS margin）。"""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    caption = QLabel(label)
    caption.setObjectName("hint")
    caption.setMinimumWidth(84)
    layout.addWidget(caption)
    layout.addWidget(widget, 1)
    return row
