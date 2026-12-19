"""结果图统一封装（10-role-ui.md §6：坐标轴 / 图例 / 导出都在 viz/ 内）。

首版结果图是静态条形图，用 Qt 原生绘制，不引入额外绘图依赖；
主题色由 app 层从 tokens.qss 注入，切主题时所有图同步重绘。
数据量 > 5 万时先降采样（角色包 §6 的硬性要求）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QIODevice, QRectF, QSaveFile, Qt
from PySide6.QtGui import QColor, QImage, QImageWriter, QLinearGradient, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from mathagent.core.lp_types import Solution

MAX_POINTS = 50_000


@dataclass(frozen=True, slots=True)
class BarSeries:
    labels: tuple[str, ...]
    values: tuple[float, ...]
    unit: str = ""


def bar_series(solution: Solution) -> BarSeries:
    """从只读 Solution 提取各变量取值；超限时等步长降采样。"""
    return value_series(solution.values)


def value_series(data: Mapping[str, float]) -> BarSeries:
    labels = tuple(data)
    values = tuple(data.values())
    if len(values) > MAX_POINTS:
        step = len(values) // MAX_POINTS + 1
        labels = labels[::step]
        values = values[::step]
    return BarSeries(labels=labels, values=values)


class BarChart(QWidget):
    """静态条形图；颜色由 set_theme_colors 注入，绝不写死。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("resultChart")
        self.setMinimumHeight(220)
        self._series = BarSeries((), ())
        # 默认取系统调色板，真实主题色由 app 层从 tokens.qss 注入（不写死颜色）
        palette = self.palette()
        self._brand = palette.highlight().color()
        self._violet = palette.highlight().color()
        self._ink = palette.windowText().color()
        self._muted = palette.mid().color()
        self._grid = palette.midlight().color()

    def set_theme_colors(self, brand: str, violet: str, ink: str, muted: str, grid: str) -> None:
        self._brand = QColor(brand)
        self._violet = QColor(violet)
        self._ink = QColor(ink)
        self._muted = QColor(muted)
        self._grid = QColor(grid)
        self.update()

    def set_series(self, series: BarSeries) -> None:
        self._series = series
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        if not self._series.values:
            painter.setPen(self._muted)
            painter.drawText(
                QRectF(0, 0, width, height),
                Qt.AlignmentFlag.AlignCenter,
                "运行求解后显示各变量取值",
            )
            return

        scale = max(abs(value) for value in self._series.values) or 1.0
        lower = min(0.0, min(self._series.values) / scale)
        upper = max(0.0, max(self._series.values) / scale)
        metrics = painter.fontMetrics()
        line = max(18, metrics.height())
        left, right, top = 72, 16, line + 3
        bottom = 2 * line + 8 + (line if lower < 0 else 0)
        plot_w, plot_h = max(1, width - left - right), max(1, height - top - bottom)
        if upper == lower:
            upper = 1.0
        span = upper - lower
        baseline = top + plot_h * upper / span
        painter.setPen(self._grid)
        for step in range(5):
            y = top + plot_h * step / 4
            painter.drawLine(left, int(y), left + plot_w, int(y))
        painter.setPen(self._muted)
        for step in range(5):
            y = top + plot_h * step / 4
            value = (upper - span * step / 4) * scale
            painter.drawText(
                QRectF(0, y - line / 2, left - 6, line),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{value:.2g}",
            )

        count = len(self._series.values)
        group = plot_w / count
        bar_w = min(48.0, group * 0.55)
        # Reserve actual text widths. Never move edge labels towards another bar.
        next_left = float(left)
        for index, value in enumerate(self._series.values):
            center = left + (index + 0.5) * group
            endpoint = baseline - (value / scale) / span * plot_h
            bar_top = min(endpoint, baseline)
            bar_h = abs(endpoint - baseline)
            x = center - bar_w / 2
            gradient = QLinearGradient(x, bar_top, x + bar_w, bar_top + bar_h)
            gradient.setColorAt(0.0, self._brand)
            gradient.setColorAt(1.0, self._violet)
            painter.fillRect(QRectF(x, bar_top, bar_w, bar_h), gradient)
            if center <= next_left:
                continue
            number = f"{value:.4g}"
            name = self._series.labels[index]
            slot = max(
                metrics.horizontalAdvance(number) + 4,
                min(max(group - 2, 32), metrics.horizontalAdvance(name) + 4),
            )
            label_x = center - slot / 2
            if label_x < next_left or center + slot / 2 > width:
                continue
            next_left = center + slot / 2 + 2
            painter.setPen(self._ink)
            painter.drawText(
                QRectF(label_x, endpoint - line - 1 if value >= 0 else endpoint, slot, line),
                Qt.AlignmentFlag.AlignCenter,
                number,
            )
            painter.setPen(self._muted)
            painter.drawText(
                QRectF(label_x, height - 2 * line - 6, slot, line),
                Qt.AlignmentFlag.AlignCenter,
                painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, int(slot) - 2),
            )

        painter.setPen(self._muted)
        unit = self._series.unit or "取值"
        painter.drawText(
            QRectF(0, height - line, width, line),
            Qt.AlignmentFlag.AlignCenter,
            f"变量  /  {unit}",
        )


def export_png(chart: QWidget, path: Path) -> bool:
    """统一的 PNG 导出入口；由结果页调用，保证图与导出同源。"""
    try:
        save_png(chart.grab().toImage(), path)
    except OSError:
        return False
    return True


def save_png(image: QImage, path: Path) -> None:
    target = QSaveFile(str(path))
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(target.errorString())
    if not QImageWriter(target, b"png").write(image):
        target.cancelWriting()
        raise OSError(f"无法保存结果图：{path}")
    if not target.commit():
        raise OSError(target.errorString())
