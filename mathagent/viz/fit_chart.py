"""Scatter observations with a reveal of the fitted expression."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QStyle, QWidget

from mathagent.core.fit_types import FitPlot
from mathagent.services.resources import Theme, tokens_for


class FitChart(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(250, 190)
        self.setAccessibleName("观测样本与拟合曲线")
        self.plot: FitPlot | None = None
        self.colors = tokens_for("dark")
        self.motion = QVariantAnimation(self)
        self.motion.setStartValue(0.0)
        self.motion.setEndValue(1.0)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.setDuration(380)
        self.motion.valueChanged.connect(self._progress)
        self.progress = 1.0
        self._size = (0, 0)
        self._curve = QPainterPath()
        self._samples = QPainterPath()

    def _progress(self, fraction: float) -> None:
        self.progress = fraction
        self.update()

    def set_theme(self, theme: Theme) -> None:
        self.colors = tokens_for(theme)
        self.update()

    def display(self, plot: FitPlot) -> None:
        self.plot = plot
        self._size = (0, 0)
        self.motion.stop()
        self._progress(1.0)
        if self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self.motion.start()

    def paintEvent(self, event: QPaintEvent) -> None:
        plot = self.plot
        if plot is None:
            return
        area = QRectF(52, 36, self.width() - 86, self.height() - 74)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._size != (self.width(), self.height()):
            self._size = (self.width(), self.height())
            self._curve = QPainterPath()
            self._samples = QPainterPath()

            def point(x: float, y: float) -> QPointF:
                return QPointF(area.left() + area.width() * x, area.bottom() - area.height() * y)

            self._curve.moveTo(point(*plot.curve[0]))
            for x, y in plot.curve:
                self._curve.lineTo(point(x, y))
            for x, y in plot.samples:
                self._samples.addEllipse(point(x, y), 3.6, 3.6)
            self._samples.setFillRule(Qt.FillRule.WindingFill)
        colors = self.colors
        for i in range(5):
            u, v = area.left() + area.width() * i / 4, area.bottom() - area.height() * i / 4
            painter.setPen(QColor(colors["ws_plot_grid"]))
            painter.drawLine(QPointF(u, area.top()), QPointF(u, area.bottom()))
            painter.drawLine(QPointF(area.left(), v), QPointF(area.right(), v))
            painter.setPen(QColor(colors["ws_axis"]))
            painter.drawText(
                QRectF(u - 30, area.bottom() + 8, 60, 20),
                Qt.AlignmentFlag.AlignCenter,
                plot.x_ticks[i],
            )
            painter.drawText(
                QRectF(0, v - 10, 43, 20),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                plot.y_ticks[i],
            )
        painter.setPen(QPen(QColor(colors["ws_trace"]), 2.3))
        painter.drawLine(52, 12, 71, 12)
        painter.drawText(80, 17, "拟合值")
        painter.save()
        painter.setClipRect(
            QRectF(0, 0, area.left() + area.width() * self.progress + 2, self.height())
        )
        painter.drawPath(self._curve)
        painter.restore()
        painter.setPen(QColor(colors["ws_limit"]))
        painter.setBrush(QColor(colors["ws_limit"]))
        painter.drawEllipse(QPointF(154, 12), 3, 3)
        painter.drawText(165, 17, "观测值")
        painter.setPen(QPen(QColor(colors["ws_paper"]), 1))
        painter.drawPath(self._samples)
        painter.end()
