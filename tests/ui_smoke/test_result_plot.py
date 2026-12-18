"""Check coordinates used by the native painter, including the narrow studio drawer."""

import pytest
from mathagent.viz import result_plot
from PySide6.QtGui import QPainter


@pytest.mark.parametrize("width", [380, 442, 850])
def test_values_and_labels_follow_bar_centers(qtbot, monkeypatch, width):
    text = {}
    bars = []

    class Recorder(QPainter):
        def drawText(self, rect, alignment, value):
            text[value] = rect
            super().drawText(rect, alignment, value)

        def fillRect(self, rect, color):
            bars.append(rect)
            super().fillRect(rect, color)

    monkeypatch.setattr(result_plot, "QPainter", Recorder)
    chart = result_plot.BarChart()
    qtbot.addWidget(chart)
    chart.resize(width, 320)
    data = dict(p1=23.5462185, p2=9.45378151, t=78.2492177, r=0.02, s=20)
    chart.set_series(result_plot.value_series(data))
    chart.grab()
    assert len(bars) == 5
    for rect, (name, value) in zip(bars, data.items(), strict=True):
        for key in (name, f"{value:.4g}"):
            assert text[key].center().x() == pytest.approx(rect.center().x())
            assert text[key].width() >= chart.fontMetrics().horizontalAdvance(key)
