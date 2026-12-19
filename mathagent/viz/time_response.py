"""Native output and actuator tracks for an immutable time-domain result."""

from __future__ import annotations

from bisect import bisect_left

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QSizePolicy, QStyle, QWidget

from mathagent.core.dynamic_types import TimeResponse
from mathagent.services.resources import Theme, tokens_for

_MAX_RENDER_POINTS = 1400


def _sample_indices(series: TimeResponse) -> tuple[int, ...]:
    size = len(series.time)
    if size <= _MAX_RENDER_POINTS:
        return tuple(range(size))
    # Keep both tracks' extrema inside each bucket so brief transients remain
    # visible when the result has many more samples than horizontal pixels.
    bucket_count = _MAX_RENDER_POINTS // 4
    stride = size / bucket_count
    indices = {0, size - 1}
    for bucket in range(bucket_count):
        start = int(bucket * stride)
        stop = min(size, int((bucket + 1) * stride))
        for values in (series.output, series.control):
            indices.add(min(range(start, stop), key=values.__getitem__))
            indices.add(max(range(start, stop), key=values.__getitem__))
    return tuple(sorted(indices))


class TimeResponseChart(QWidget):
    """Two aligned tracks, baseline comparison, and exact sample readout."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("timeResponseChart")
        self.setMinimumSize(360, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("时域响应图：输出、控制量与基线")
        self.setMouseTracking(True)
        self._colors = tokens_for("light")
        self.response: TimeResponse | None = None
        self.baseline: TimeResponse | None = None
        self._cursor_x: float | None = None
        self._playhead_index: int | None = None
        self._reveal_progress = 1.0
        self.reveal_animation = QVariantAnimation(self)
        self.reveal_animation.setObjectName("responseRevealAnimation")
        self.reveal_animation.setDuration(220)
        self.reveal_animation.setStartValue(0.0)
        self.reveal_animation.setEndValue(1.0)
        self.reveal_animation.valueChanged.connect(self._set_reveal_progress)
        self._current_indices: tuple[int, ...] = ()
        self._baseline_indices: tuple[int, ...] = ()
        self._ranges: tuple[tuple[float, float], ...] = ()
        self._paths: list[tuple[QPainterPath, QPainterPath]] = []
        self._path_size = (0, 0)

    def set_theme(self, theme: Theme) -> None:
        self._colors = tokens_for(theme)
        self.update()

    def set_response(
        self, response: TimeResponse | None, baseline: TimeResponse | None = None
    ) -> None:
        """Install a solver result and reveal it in 220 ms."""
        self.response, self.baseline = response, baseline
        self._cursor_x = None
        self._playhead_index = None
        self._current_indices = _sample_indices(response) if response else ()
        self._baseline_indices = _sample_indices(baseline) if baseline else ()
        self._ranges = ()
        if response:
            ranges = []
            for channel in ("output", "control"):
                values: tuple[float, ...] = getattr(response, channel)
                extra: tuple[float, ...] = getattr(baseline, channel) if baseline else ()
                if channel == "output":
                    extra += (response.target,)
                low, high = min(values + extra), max(values + extra)
                span = max(high - low, abs(high) * 0.02, abs(low) * 0.02, 1.0e-6)
                ranges.append((low - span * 0.1, high + span * 0.1))
            self._ranges = tuple(ranges)
        self._paths.clear()
        self._path_size = (0, 0)
        self.reveal_animation.stop()
        self._reveal_progress = 1.0
        if (
            response
            and self.isVisible()
            and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate)
        ):
            self._reveal_progress = 0.0
            self.reveal_animation.start()
        self.update()

    @property
    def playhead_index(self) -> int | None:
        """Return the sample currently highlighted by response playback."""
        return self._playhead_index

    def set_playhead(self, index: int | None) -> None:
        """Highlight an exact sample from the immutable solver response."""
        if self.response is None or index is None:
            self._playhead_index = None
        else:
            self._playhead_index = min(max(index, 0), len(self.response.time) - 1)
        self.update()

    def _set_reveal_progress(self, value: object) -> None:
        if isinstance(value, int | float):
            self._reveal_progress = float(value)
        self.update()

    def _tracks(self) -> tuple[QRectF, QRectF]:
        left, top, bottom, gap = 62.0, 64.0, 46.0, 34.0
        metrics = self.fontMetrics()
        for low, high in self._ranges:
            for i in range(5):
                left = max(left, 13.0 + metrics.horizontalAdvance(f"{low+(high-low)*i/4:.4g}"))
        height = max(35.0, (self.height() - top - bottom - gap) / 2)
        width = max(40.0, self.width() - left - 24.0)
        return (
            QRectF(left, top, width, height),
            QRectF(left, top + height + gap, width, height),
        )

    def _time_end(self) -> float:
        if self.response is None:
            return 1.0
        return max(
            self.response.time[-1],
            self.baseline.time[-1] if self.baseline else 0.0,
            1.0e-9,
        )

    def _point(self, rect: QRectF, channel: int, time: float, value: float) -> QPointF:
        low, high = self._ranges[channel]
        return QPointF(
            rect.left() + rect.width() * time / self._time_end(),
            rect.bottom() - rect.height() * (value - low) / (high - low),
        )

    def _path(
        self, rect: QRectF, channel: int, series: TimeResponse, indices: tuple[int, ...]
    ) -> QPainterPath:
        values = series.output if channel == 0 else series.control
        path = QPainterPath(self._point(rect, channel, series.time[0], values[0]))
        for index in indices[1:]:
            if channel == 1:
                path.lineTo(self._point(rect, channel, series.time[index], values[index - 1]))
            path.lineTo(self._point(rect, channel, series.time[index], values[index]))
        return path

    def _prepare_paths(self, tracks: tuple[QRectF, QRectF]) -> None:
        if self.response is None or self._path_size == (self.width(), self.height()):
            return
        self._paths = []
        for channel, rect in enumerate(tracks):
            current = self._path(rect, channel, self.response, self._current_indices)
            baseline = (
                self._path(rect, channel, self.baseline, self._baseline_indices)
                if self.baseline
                else QPainterPath()
            )
            self._paths.append((current, baseline))
        self._path_size = self.width(), self.height()

    def _draw_grid(self, painter: QPainter, rect: QRectF, channel: int) -> None:
        low, high = self._ranges[channel]
        metrics = QFontMetrics(painter.font())
        divisions = 4 if rect.height() >= 90 else 2
        for index in range(divisions + 1):
            ratio = index / divisions
            y = rect.bottom() - rect.height() * ratio
            painter.setPen(QPen(QColor(self._colors["ws_plot_grid"]), 1.0))
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(QColor(self._colors["ws_axis"]))
            painter.drawText(
                QRectF(3, y - metrics.height() / 2, rect.left() - 13, metrics.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{low + (high - low) * ratio:.4g}",
            )
        if channel == 0:
            return
        for index in range(5):
            ratio = index / 4
            x = rect.left() + rect.width() * ratio
            painter.drawText(
                QRectF(x - 30, rect.bottom() + 7, 60, metrics.height()),
                Qt.AlignmentFlag.AlignHCenter,
                f"{self._time_end() * ratio:.3g}",
            )

    def _draw_legend(self, painter: QPainter) -> None:
        labels = [("当前", "ws_trace", Qt.PenStyle.SolidLine)]
        if self.baseline:
            labels.append(("基线", "ws_axis", Qt.PenStyle.DashLine))
        x = self.width() - 24 - len(labels) * 69
        for title, color, style in labels:
            painter.setPen(QPen(QColor(self._colors[color]), 1.7, style))
            painter.drawLine(QPointF(x, 23), QPointF(x + 17, 23))
            painter.setPen(QColor(self._colors["ws_ink"]))
            painter.drawText(QPointF(x + 23, 27), title)
            x += 69

    def _draw_hover(self, painter: QPainter, tracks: tuple[QRectF, QRectF]) -> None:
        first = tracks[0]
        if self.response is None:
            return
        index = self._playhead_index
        inspecting = False
        if self._cursor_x is not None and first.left() <= self._cursor_x <= first.right():
            time = (self._cursor_x - first.left()) / first.width() * self._time_end()
            times = self.response.time
            if time <= times[-1]:
                inspecting = True
                index = bisect_left(times, time)
                if index and time - times[index - 1] < times[index] - time:
                    index -= 1
        if index is None:
            return
        x = first.left() + first.width() * self.response.time[index] / self._time_end()
        if inspecting:
            pen = QPen(QColor(self._colors["ws_axis"]), 1, Qt.PenStyle.DotLine)
        else:
            pen = QPen(QColor(self._colors["ws_trace"]), 1.4)
        for channel, rect in enumerate(tracks):
            painter.setPen(pen)
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            values = self.response.output if channel == 0 else self.response.control
            point = self._point(rect, channel, self.response.time[index], values[index])
            painter.setPen(QPen(QColor(self._colors["ws_plot"]), 2))
            painter.setBrush(QColor(self._colors["ws_trace"]))
            painter.drawEllipse(point, 4.0, 4.0)
        label = (
            f"t {self.response.time[index]:.4g} s    "
            f"y {self.response.output[index]:.5g}    "
            f"u {self.response.control[index]:.5g}"
        )
        metrics = QFontMetrics(painter.font())
        painter.setPen(QColor(self._colors["ws_ink"]))
        painter.drawText(
            QRectF(180, first.top() - 27, first.right() - 180, metrics.height()),
            Qt.AlignmentFlag.AlignRight,
            metrics.elidedText(label, Qt.TextElideMode.ElideRight, int(first.right() - 180)),
        )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._cursor_x = float(event.position().x())
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        self._cursor_x = None
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._colors["ws_plot"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)
        painter.setPen(QColor(self._colors["ws_ink"]))
        painter.drawText(QPointF(18, 27), "时域响应")
        self._draw_legend(painter)
        response = self.response
        if response is None:
            painter.setPen(QColor(self._colors["ws_muted"]))
            painter.drawText(
                QRectF(16, 46, self.width() - 32, self.height() - 62),
                Qt.AlignmentFlag.AlignCenter,
                "运行仿真后查看输出与控制量",
            )
            return
        tracks = self._tracks()
        self._prepare_paths(tracks)
        for channel, rect in enumerate(tracks):
            self._draw_grid(painter, rect, channel)
            painter.setPen(QColor(self._colors["ws_ink"]))
            painter.drawText(QPointF(18, rect.top() - 12), ("输出 y", "控制 u")[channel])
            current, baseline = self._paths[channel]
            painter.save()
            painter.setClipRect(rect.adjusted(-2, -2, 2, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(self._colors["ws_axis"]), 1.4, Qt.PenStyle.DashLine))
            painter.drawPath(baseline)
            painter.setClipRect(
                QRectF(
                    rect.left() - 2,
                    rect.top() - 2,
                    rect.width() * self._reveal_progress + 4,
                    rect.height() + 4,
                )
            )
            painter.setPen(QPen(QColor(self._colors["ws_trace"]), 2.1))
            painter.drawPath(current)
            painter.restore()
        first = tracks[0]
        target_y = self._point(first, 0, 0, response.target).y()
        painter.setPen(QPen(QColor(self._colors["ws_limit"]), 1.0, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(first.left(), target_y), QPointF(first.right(), target_y))
        painter.drawText(
            QPointF(first.left() + 14, first.top() - 12),
            f"目标 {response.target:.4g}",
        )
        self._draw_hover(painter, tracks)
        painter.setPen(QColor(self._colors["ws_muted"]))
        caption = f"时间 / s    ·    {len(response.time):,} 个采样点"
        painter.drawText(QPointF(18, self.height() - 13), caption)
