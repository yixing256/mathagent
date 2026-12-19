"""A projected Möbius strip. Only visible surfaces request repaints."""

from __future__ import annotations

from math import cos, sin, tau
from random import Random
from time import monotonic

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import QStyle, QWidget

from mathagent.services.resources import tokens_for


def _mix(a: QColor, b: QColor, weight: float) -> QColor:
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * weight,
        a.greenF() + (b.greenF() - a.greenF()) * weight,
        a.blueF() + (b.blueF() - a.blueF()) * weight,
    )


class Orbit(QWidget):
    """One half twist per revolution. The rim is continuous across the seam."""

    def __init__(self, compact: bool = False) -> None:
        super().__init__()
        self.compact = compact
        self.colors = tokens_for("dark")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.timer = QTimer(self)
        self.timer.setInterval(50 if compact else 40)
        self.timer.timeout.connect(self.update)
        self.moving = True
        self.phase = 0.0
        rng = Random(71)
        self.stars = [(rng.random(), rng.random(), rng.random()) for _ in range(270)]
        count = 60 if compact else 200
        self.rim = [
            (cos(tau * k / count), sin(tau * k / count), tau * k / count) for k in range(count + 1)
        ]
        self.order = sorted(range(count), key=lambda k: self.rim[k][1] + self.rim[k + 1][1])

    def animate(self, enabled: bool) -> None:
        self.moving = enabled
        if (
            enabled
            and self.isVisible()
            and not self.window().isMinimized()
            and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate)
        ):
            self.timer.start()
        else:
            self.timer.stop()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.animate(self.moving)

    def hideEvent(self, event: QHideEvent) -> None:
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.timer.isActive():
            period = 12 if self.compact else 60
            self.phase = monotonic() % period * tau / period
        t = self.phase
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        size = max(1.0, min(w * 0.385, h * 0.447))
        p.translate(w * 0.5, h * 0.50)
        p.rotate(-14 + 3 * sin(3 * t))
        p.scale(size, size)
        ramp = QLinearGradient(QPointF(-0.93, 0.42), QPointF(0.9, -0.46))
        ramp.setColorAt(0, QColor(self.colors["ws_orbit_start"]))
        ramp.setColorAt(0.51, QColor(self.colors["ws_trace"]))
        ramp.setColorAt(1, QColor(self.colors["ws_orbit_end"]))
        strands = 5 if self.compact else 14
        for i in range(strands):
            offset = i / (strands - 1) - 0.5
            line = QPolygonF()
            for x, y, u in self.rim:
                # Maintain a visible ribbon at the crossing as its twist travels
                # around the two loops, even on a high-DPI display.
                twist = 0.5 + 0.5 * sin(u + 3 * t)
                extent = offset * (0.13 + 0.23 * twist)
                line.append(
                    QPointF(
                        x * (0.94 + extent * cos(u + 2 * t)),
                        1.20 * x * y
                        + extent * (sin(2 * u - 3 * t) + 0.64 * y)
                        + 0.03 * x * sin(4 * t),
                    )
                )
            pen = QPen()
            pen.setBrush(ramp)
            pen.setCosmetic(True)
            pen.setWidthF((0.90 if self.compact else 1.03) * self.devicePixelRatioF())
            p.setPen(pen)
            p.setOpacity(0.73 + 0.26 * (0.5 + 0.5 * cos(7 * t - 4 * offset)))
            p.drawPolyline(line)
        if self.compact:
            # Follow the deformed centre line so the highlight stays on the ribbon.
            u = 2 * t
            x = cos(u)
            point = QPointF(0.94 * x, 1.20 * x * sin(u) + 0.03 * x * sin(4 * t))
            light = QColor(self.colors["ws_trace"])
            halo = QRadialGradient(point, 0.22)
            halo.setColorAt(0, light.lighter(155))
            light.setAlpha(0)
            halo.setColorAt(1, light)
            p.setOpacity(1)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(point, 0.22, 0.22)
            p.setBrush(QColor(self.colors["ws_trace"]).lighter(165))
            p.drawEllipse(point, 0.055, 0.055)
        p.end()


class SkyBand(QWidget):
    """An oblique orbit with one illuminated point for each workspace page."""

    def __init__(self) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setObjectName("skyBand")
        self.index = 0
        rng = Random(193)
        self.stars = [(rng.random(), rng.random(), rng.random()) for _ in range(110)]

    def paintEvent(self, event: QPaintEvent) -> None:
        w, h = self.width(), self.height()
        if w < 130:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = self.palette().color(self.foregroundRole())
        for x, y, z in self.stars:
            ink.setAlphaF((0.18 + 0.62 * z**3) * sin(x * tau / 2))
            p.setPen(QPen(ink, 0.5 + z))
            p.drawPoint(QPointF(x * w, y * h))

        def point(u: float, offset: float = 0.0) -> QPointF:
            return QPointF(w * u, h * (0.53 + (0.24 + offset) * sin(tau * u - 0.7)))

        for k in range(5):
            ink.setAlphaF(0.31 if not k else 0.10)
            p.setPen(QPen(ink, 0.85))
            p.drawPolyline(QPolygonF([point(i / 100, 0.054 * k) for i in range(3, 98)]))
        p.setPen(Qt.PenStyle.NoPen)
        for k in range(11):
            center = point(0.065 + k * 0.087)
            selected = k == self.index
            if selected:
                glow = QRadialGradient(center, 16)
                ink.setAlphaF(0.56)
                glow.setColorAt(0, ink)
                ink.setAlphaF(0)
                glow.setColorAt(1, ink)
                p.setBrush(glow)
                p.drawEllipse(center, 16, 16)
            ink.setAlphaF(1 if selected else 0.52)
            p.setBrush(ink)
            radius = 2.7 if selected else 1.4
            p.drawEllipse(center, radius, radius)
        p.end()


class Contours(QWidget):
    """Static family of projected curves for pages without a data series."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("mathContours")
        self.setMinimumHeight(96)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = self.palette().color(self.foregroundRole())
        w, h = self.width(), min(self.height(), 380)
        p.translate(0, (self.height() - h) / 2)
        for k in range(31):
            v = k / 30
            ink.setAlphaF(0.10 + 0.34 * v**3)
            p.setPen(QPen(ink, 1.0))
            curve = QPolygonF()
            for i in range(201):
                u = i / 200
                y = sin(tau * u * 1.5 - 3 * v) * sin(u * tau / 2) ** 2
                curve.append(QPointF(u * w, h * (0.42 + v * 0.16 + 0.33 * y)))
            p.drawPolyline(curve)
        p.end()
