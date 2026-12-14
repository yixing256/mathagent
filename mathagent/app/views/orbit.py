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
        self.timer.setInterval(68 if compact else 40)
        self.timer.timeout.connect(self.update)
        self.moving = True
        self.phase = 0.0
        rng = Random(71)
        self.stars = [(rng.random(), rng.random(), rng.random()) for _ in range(270)]
        count = 44 if compact else 112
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
            self.phase = monotonic() % 60 * tau / 60
        t = self.phase
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        size = max(1.0, min(w * 0.32, h * 0.375))
        base = QColor(self.colors["ws_canvas"])
        ice = QColor(self.colors["ws_accent"])
        blue = QColor(self.colors["ws_trace"])
        edge = QColor(self.colors["ws_ink"])
        if not self.compact:
            haze = QRadialGradient(QPointF(w * 0.54, h * 0.48), min(w, h) * 0.53)
            haze.setColorAt(0, _mix(base, blue, 0.18))
            haze.setColorAt(1, base)
            p.fillRect(self.rect(), haze)
            for x, y, z in self.stars:
                if 0.05 < x < 0.95:
                    p.setPen(QPen(_mix(base, ice, 0.12 + 0.65 * z**4), 0.6 + z * 0.65))
                    p.drawPoint(QPointF(x * w, y * h))
        p.translate(w * 0.5, h * 0.5)
        p.rotate(-19 + 5 * sin(3 * t))
        p.scale(size, size)
        tilt = 0.56 + 0.07 * sin(4 * t)
        roll = 1.94 + 3 * t
        points = []
        for x, y, u in self.rim:
            angle = u * 0.5 + roll
            scale = 1 / (1 - 0.09 * y)
            center = QPointF(x, y * sin(tilt)) * scale
            extent = QPointF(
                x * cos(angle), y * cos(angle) * sin(tilt) - sin(angle) * cos(tilt)
            ) * (0.39 * scale)
            points.append((center - extent, center + extent))
        pen = QPen()
        pen.setCosmetic(True)
        pen.setWidthF(0.95)
        for k in self.order:
            a, b = points[k]
            d, c = points[k + 1]
            _, y, u = self.rim[k]
            shine = (0.5 + 0.5 * cos(2 * u - 7 * t)) ** 6
            face = _mix(base, blue, 0.24 + 0.15 * y + 0.26 * shine)
            light = _mix(blue, ice, 0.48 + 0.46 * sin(u - 2 * t))
            hi = _mix(light, edge, 0.16 + 0.66 * shine)
            g = QLinearGradient(a, b)
            g.setColorAt(0, hi)
            g.setColorAt(0.12, light)
            g.setColorAt(0.42 + 0.22 * sin(u + 3 * t), face)
            g.setColorAt(0.87, _mix(face, light, 0.43))
            g.setColorAt(1, hi)
            pen.setBrush(g)
            p.setPen(pen)
            p.setBrush(g)
            p.drawPolygon(QPolygonF([a, b, c, d]))
            if size > 60:
                p.setPen(QPen(_mix(face, base, 0.48), 0.55 / size))
                p.drawLines(
                    [
                        pt
                        for n in range(1, 21)
                        for pt in (a + (b - a) * (n / 21), d + (c - d) * (n / 21))
                    ]
                )
            p.setPen(QPen(hi, 1.15 / size))
            p.drawLine(a, d)
            p.drawLine(b, c)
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
        for k in range(8):
            center = point(0.115 + k * 0.11)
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
