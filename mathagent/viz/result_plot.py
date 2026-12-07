"""结果图统一封装（10-role-ui.md §6：坐标轴 / 图例 / 导出都在 viz/ 内）。

首版结果图是静态条形图，用 Qt 原生绘制，不引入额外绘图依赖；
主题色由 app 层从 tokens.qss 注入，切主题时所有图同步重绘。
数据量 > 5 万时先降采样（角色包 §6 的硬性要求）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPaintEvent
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
    labels = tuple(solution.values.keys())
    values = tuple(solution.values.values())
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
        left, right, top, bottom = 52, 16, 18, 34
        plot_w, plot_h = max(1, width - left - right), max(1, height - top - bottom)
        baseline = top + plot_h

        if not self._series.values:
            painter.setPen(self._muted)
            painter.drawText(QRectF(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, "运行求解后显示各变量取值")
            return

        ceiling = max(max(self._series.values, default=0.0), 1.0) * 1.15
        painter.setPen(self._grid)
        for step in range(5):
            y = top + plot_h * step / 4
            painter.drawLine(left, int(y), left + plot_w, int(y))
        painter.setPen(self._muted)
        for step in range(5):
            y = top + plot_h * step / 4
            value = ceiling * (1 - step / 4)
            painter.drawText(QRectF(0, y - 9, left - 6, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{value:.2g}")

        count = len(self._series.values)
        group = plot_w / count
        bar_w = min(48.0, group * 0.55)
        for index, value in enumerate(self._series.values):
            center = left + (index + 0.5) * group
            bar_h = max(1.0, value / ceiling * plot_h)
            x = center - bar_w / 2
            gradient = QLinearGradient(x, baseline - bar_h, x + bar_w, baseline)
            gradient.setColorAt(0.0, self._brand)
            gradient.setColorAt(1.0, self._violet)
            painter.fillRect(QRectF(x, baseline - bar_h, bar_w, bar_h), gradient)
            painter.setPen(self._ink)
            painter.drawText(QRectF(center - group / 2, baseline - bar_h - 20, group, 18), Qt.AlignmentFlag.AlignCenter, f"{value:.4g}")
            painter.setPen(self._muted)
            painter.drawText(QRectF(center - group / 2, baseline + 6, group, 20), Qt.AlignmentFlag.AlignCenter, self._series.labels[index])

        painter.setPen(self._muted)
        unit = self._series.unit or "取值"
        painter.drawText(QRectF(0, height - 16, width, 16), Qt.AlignmentFlag.AlignCenter, f"横轴：变量 ID · 纵轴：{unit} · 蓝紫渐变=本次运行")


def export_png(chart: QWidget, path: Path) -> bool:
    """统一的 PNG 导出入口；由结果页调用，保证图与导出同源。"""
    return chart.grab().save(str(path), "PNG")
