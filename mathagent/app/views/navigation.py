"""Small, scalable history controls shared by the menu and provider page."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPaintEvent, QPalette, QPen
from PySide6.QtWidgets import QToolButton


class Chevron(QToolButton):
    def __init__(self, *, forward: bool = False) -> None:
        super().__init__()
        self.setObjectName("historyChevron")
        self.setFixedSize(30, 28)
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._direction = 1 if forward else -1

    def paintEvent(self, event: QPaintEvent) -> None:
        # Paint in logical coordinates so fractional Windows scaling keeps both
        # strokes equal. A separate hit area keeps the thin glyph easy to use.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.ButtonText)
        if not self.isEnabled():
            painter.setOpacity(0.46)
        pen = QPen(color, 1.55)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if self.hasFocus():
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 5, 5)
        painter.translate(self.width() / 2, self.height() / 2)
        dx = self._direction * 2.45
        path = QPainterPath(QPointF(-dx, -5.1))
        path.lineTo(dx, 0)
        path.lineTo(-dx, 5.1)
        painter.drawPath(path)
        painter.end()
