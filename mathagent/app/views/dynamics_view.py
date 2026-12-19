"""Edit one dynamic system in both workspace views and compare recorded runs."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import replace
from typing import cast

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QPointF,
    QRectF,
    QSignalBlocker,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QHideEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import workspace as W
from mathagent.app.i18n import zh_CN as T
from mathagent.core.contracts import JsonObject, JsonValue, new_id
from mathagent.core.dynamic_types import DynamicModel, TimeResponse, transfer_plant
from mathagent.services.resources import Theme, tokens_for
from mathagent.viz.time_response import TimeResponseChart

_MODES = {"step": "开环阶跃", "pid": "采样 PID", "lqr": "离散 LQR", "train": "策略训练"}
_PARAMS = {
    "step": "输入幅值",
    "pid": "Kp / Ki / Kd",
    "lqr": "Q 对角元 / R",
    "train": "初态扰动 / 控制惩罚 / 增益界",
}
_REPLAY_DURATION_MS = 5000


def _button(title: str, name: str) -> QPushButton:
    button = QPushButton(title)
    button.setObjectName(name)
    return button


def _label(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _vector(text: str) -> list[float]:
    try:
        return [float(v) for v in text.replace("，", ",").split(",")]
    except ValueError as exc:
        raise ValueError("数值向量请用逗号分隔") from exc


def _numbers(values: tuple[float, ...]) -> str:
    return ", ".join(str(v) for v in values)


def _draw_shadow(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    colors: dict[str, str],
    *,
    node: bool = False,
) -> None:
    """Feather just the edges in logical pixels, independent of monitor scale."""
    prefix = "ws_node" if node else "ws_shadow"
    spread = int(colors[f"{prefix}_spread"])
    drop = int(colors[f"{prefix}_drop"])
    color = QColor(colors["ws_shadow"])
    opacity = color.alphaF()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for distance in range(spread, 0, -1):
        # Let the wider strokes fall further below the surface. The innermost
        # stroke stays in contact with its edge even at 200% Windows scaling.
        shadow = rect.translated(0, drop * distance / spread)
        color.setAlphaF(opacity * (spread + 1 - distance) / (spread * spread))
        painter.setPen(QPen(color, 2 * distance - 1))
        painter.drawRoundedRect(shadow, radius, radius)


class _RaisedSurface(QWidget):
    """Keep the shadow outside the scrolling or animated content."""

    def __init__(self, content: QWidget, colors: dict[str, str], fill: str) -> None:
        super().__init__()
        self.colors = colors
        self._content = content
        self._fill = fill
        spread = int(colors["ws_shadow_spread"])
        drop = int(colors["ws_shadow_drop"])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(spread, spread - drop, spread, spread + drop)
        layout.addWidget(content)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self._content.geometry())
        radius = float(self.colors["radius_card"].removesuffix("px"))
        _draw_shadow(painter, rect, radius, self.colors)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.colors[self._fill]))
        painter.drawRoundedRect(rect, radius, radius)


class SignalFlow(QWidget):
    """Inspect the actual control topology with a short, user-triggered pulse."""

    activated = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(96)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("信号通路，点击模块编辑目标、控制器或对象")
        self.colors = tokens_for("light")
        self.mode = "pid"
        self.target = 45.0
        self._sample: tuple[float, float] | None = None
        self._phase = 1.0
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(700)
        self._motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._motion.setStartValue(0.0)
        self._motion.setEndValue(1.0)
        self._motion.valueChanged.connect(self._move)

    def _move(self, value: float) -> None:
        self._phase = value
        self.update()

    def pulse(self) -> None:
        if self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self._motion.start()

    def set_sample(self, response: TimeResponse | None, index: int = 0) -> None:
        self._motion.stop()
        if response is None:
            self._phase = 1.0
            self._sample = None
        else:
            self._phase = index / (len(response.time) - 1)
            self._sample = response.control[index], response.output[index]
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit(min(3, max(0, int(event.position().x() * 4 / self.width()))))
            if self._sample is None:
                self.pulse()
        super().mousePressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        segment = self.width() / 4
        width = min(145.0, segment - 38)
        labels = (
            "输入幅值" if self.mode == "step" else "目标输出",
            _MODES[self.mode],
            "执行器",
            "动态对象",
        )
        detail = (
            f"{self.target:g}",
            "u → y" if self.mode == "step" else "e → u",
            f"u = {self._sample[0]:.5g}" if self._sample else "上下限约束",
            f"y = {self._sample[1]:.5g}" if self._sample else "dx/dt = Ax + Bu",
        )
        for i in range(4):
            x = segment * i + (segment - width) / 2
            box = QRectF(x, 10, width, 48)
            _draw_shadow(p, box, 10, c, node=True)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["ws_paper"]))
            p.drawRoundedRect(box, 10, 10)
            p.setPen(QColor(c["ws_ink"]))
            p.drawText(box.adjusted(4, 3, -4, -23), Qt.AlignmentFlag.AlignCenter, labels[i])
            p.setPen(QColor(c["ws_muted"]))
            p.drawText(box.adjusted(3, 23, -3, -4), Qt.AlignmentFlag.AlignCenter, detail[i])
            if i < 3:
                start = QPointF(x + width, 34)
                end = QPointF(x + segment, 34)
                p.setPen(QPen(QColor(c["ws_accent"]), 1.2))
                p.drawLine(start, end)
                p.drawLine(end, end + QPointF(-5, -3))
                p.drawLine(end, end + QPointF(-5, 3))
                if self._phase < 1:
                    travel = (self._phase * 4) % 1
                    point = start + QPointF(6 + travel * (segment - width - 14), 0)
                    p.setPen(QPen(QColor(c["ws_canvas"]), 1.5))
                    p.setBrush(QColor(c["ws_accent"]))
                    p.drawEllipse(point, 4, 4)
        if self.mode != "step":
            left, right = segment * 1.5, segment * 3.5
            p.setPen(QPen(QColor(c["ws_axis"]), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(right, 58), QPointF(right, 79))
            p.drawLine(QPointF(right, 79), QPointF(left, 79))
            p.drawLine(QPointF(left, 79), QPointF(left, 58))
            p.setPen(QColor(c["ws_muted"]))
            p.fillRect(QRectF((left + right) / 2 - 46, 68, 92, 21), QColor(c["ws_canvas"]))
            p.drawText(
                QRectF((left + right) / 2 - 46, 68, 92, 21),
                Qt.AlignmentFlag.AlignCenter,
                "全状态反馈" if self.mode in ("lqr", "train") else "输出反馈",
            )


class DynamicsView(QWidget):
    requested = Signal()
    sentenceRequested = Signal(str)
    created = Signal()
    historyRequested = Signal()
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.model: DynamicModel | None = None
        self.snapshot: JsonObject = {}
        self.baseline: TimeResponse | None = None
        self.response: TimeResponse | None = None
        self._busy = False
        self._populating = False
        self._baseline_revision = ""
        self._result_revision = ""
        self._response_is_current = False
        self._expert = False
        self._replay_index = 0
        self._replay_start_index = 0
        self._replay_elapsed = QElapsedTimer()
        self._replay_timer = QTimer(self)
        self._replay_timer.setInterval(33)
        self._replay_timer.timeout.connect(self._advance_replay)
        self._colors = tokens_for("light")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(7)
        heading = QHBoxLayout()
        heading.addWidget(_label("动态系统", "workspaceTitle"))
        heading.addSpacing(8)
        guide = _label("建对象 · 选控制器 · 仿真 · 对比", "sheetMeta")
        guide.setWordWrap(False)
        heading.addWidget(guide)
        heading.addStretch()
        self.revision = _label("", "sheetMeta")
        heading.addWidget(self.revision)
        root.addLayout(heading)
        ai = QHBoxLayout()
        ai.setSpacing(8)
        ai.addWidget(_label("问题描述", "sheetMeta"))
        self.prompt = QLineEdit()
        self.prompt.setObjectName("modelIntent")
        self.prompt.setAccessibleName("动态系统问题描述")
        self.prompt.setPlaceholderText(
            "例如，建一个电机 PID，目标 1500 rpm。未指定参数采用仿真示例值。"
        )
        self.propose = _button("建模并仿真", "quietAction")
        ai.addWidget(self.prompt, 1)
        ai.addWidget(self.propose)
        root.addLayout(ai)
        for i in range(ai.count()):
            ai.itemAt(i).widget().hide()
        self.toolbar = QHBoxLayout()
        self.new_plant = _button("新建一阶对象…", "quietAction")
        self.new_tf = _button("传递函数…", "quietAction")
        self.raw = _button("状态空间…", "quietAction")
        self.run = _button("运行仿真", "focalAction")
        self.run.setToolTip("运行当前修订 · Ctrl+Enter")
        for btn in (self.new_plant, self.new_tf, self.raw, self.run):
            self.toolbar.addWidget(btn)
        self.toolbar.addStretch()
        self.pin = _button("固定基线", "quietAction")
        self.history = _button("运行记录与导出", "quietAction")
        self.toolbar.addWidget(self.pin)
        self.toolbar.addWidget(self.history)
        root.addLayout(self.toolbar)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._empty_page())
        workspace = QWidget()
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        workspace.setLayout(body)
        self.pages.addWidget(workspace)
        root.addWidget(self.pages, 1)
        box = QWidget()
        controls = QVBoxLayout(box)
        controls.setContentsMargins(16, 14, 16, 14)
        controls.setSpacing(9)
        controls.addWidget(_label("模型参数", "panelHeading"))
        self.plant = _label("尚未建立对象", "sheetHint")
        controls.addWidget(self.plant)
        self.equations = QPlainTextEdit()
        self.equations.setObjectName("modelCode")
        self.equations.setReadOnly(True)
        self.equations.setMaximumHeight(68)
        self.equations.setAccessibleName("当前模型状态空间矩阵")
        controls.addWidget(self.equations)
        self.form_widget = QWidget()
        form = QFormLayout(self.form_widget)
        form.setContentsMargins(0, 5, 0, 0)
        form.setSpacing(7)
        self.mode = QComboBox()
        for key, value in _MODES.items():
            self.mode.addItem(value, key)
        form.addRow("控制方式", self.mode)
        self.params = QLineEdit()
        self.param_label = _label("", "sheetMeta")
        form.addRow(self.param_label, self.params)
        self.target = QLineEdit()
        self.limits = QLineEdit()
        self.dt = QLineEdit()
        self.steps = QLineEdit()
        self.x0 = QLineEdit()
        for title, field in (
            ("目标输出", self.target),
            ("输入上下限", self.limits),
            ("初始状态", self.x0),
            ("采样周期 / s", self.dt),
            ("仿真步数", self.steps),
        ):
            form.addRow(title, field)
            field.setAccessibleName(title)
        controls.addWidget(self.form_widget)
        self.source = _button("编辑状态空间文档…", "quietAction")
        self.source.clicked.connect(self._document)
        controls.addWidget(self.source)
        controls.addStretch(1)
        scroller = QScrollArea()
        scroller.setObjectName("parameterScroll")
        scroller.setFrameShape(QFrame.Shape.NoFrame)
        scroller.setWidgetResizable(True)
        scroller.setWidget(box)
        scroller.setFixedWidth(300)
        body.addWidget(_RaisedSurface(scroller, self._colors, "ws_paper"))
        curves = QVBoxLayout()
        curves.setContentsMargins(0, 0, 0, 0)
        curves.setSpacing(4)
        self.flow = SignalFlow()
        curves.addWidget(self.flow)
        self.chart = TimeResponseChart()
        curves.addWidget(_RaisedSurface(self.chart, self._colors, "ws_plot"), 1)
        replay_row = QHBoxLayout()
        inset = int(self._colors["ws_shadow_spread"])
        replay_row.setContentsMargins(inset, 0, inset, 0)
        replay_row.setSpacing(8)
        self.replay_title = _label(T.REPLAY_TITLE, "sheetMeta")
        self.replay_button = _button(T.REPLAY_PLAY, "quietAction")
        self.replay_button.setFixedWidth(56)
        self.replay_slider = QSlider(Qt.Orientation.Horizontal)
        self.replay_slider.setObjectName("responseReplay")
        self.replay_slider.setMinimumHeight(22)
        self.replay_slider.setAccessibleName(T.REPLAY_TITLE)
        self.replay_slider.setRange(0, 0)
        self.replay_slider.setEnabled(False)
        self.replay_readout = _label(T.REPLAY_IDLE, "sheetMeta")
        self.replay_readout.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.replay_readout.setMinimumWidth(112)
        replay_row.addWidget(self.replay_title)
        replay_row.addWidget(self.replay_button)
        replay_row.addWidget(self.replay_slider, 1)
        replay_row.addWidget(self.replay_readout)
        curves.addLayout(replay_row)
        self.metrics = _label("", "inspectorSection")
        self.metrics.setIndent(inset)
        curves.addWidget(self.metrics)
        self.gain = _label("", "modelGain")
        self.gain.setIndent(inset)
        curves.addWidget(self.gain)
        body.addLayout(curves, 1)
        self.feedback = _label("", "sheetMeta")
        root.addWidget(self.feedback)
        self.new_plant.clicked.connect(self._first_order)
        self.new_tf.clicked.connect(self._transfer)
        self.raw.clicked.connect(self._document)
        self.run.clicked.connect(self.requested)
        self.replay_button.clicked.connect(self._toggle_replay)
        self.replay_slider.sliderPressed.connect(self._pause_replay)
        self.replay_slider.valueChanged.connect(self._seek_replay)
        self.prompt.textChanged.connect(self._actions)
        self.propose.clicked.connect(self._submit_sentence)
        self.prompt.returnPressed.connect(self._submit_sentence)
        self.pin.clicked.connect(self._pin)
        self.history.clicked.connect(self.historyRequested)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.flow.activated.connect(self._edit_node)
        for field in (self.params, self.target, self.limits, self.dt, self.steps, self.x0):
            field.textChanged.connect(self._edited)
        self.clear()

    def _empty_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("experimentEntry")
        layout = QHBoxLayout(page)
        layout.setContentsMargins(24, 12, 12, 12)
        layout.setSpacing(24)
        guide = QVBoxLayout()
        guide.setSpacing(8)
        guide.addWidget(_label("从物理对象开始", "sheetHeading"))
        guide.addWidget(_label("从下方选择控制对象，或在模型搭建中使用建模助手。", "sheetHint"))
        guide.addSpacing(18)
        for name, help_text, callback in (
            ("一阶对象", "温控、液位、速度等惯性环节", self._first_order),
            ("传递函数", "输入分子与分母，构建动态对象", self._transfer),
            ("状态空间", "自行定义 A、B、C 矩阵和初始状态", self._document),
        ):
            btn = _button(name + "…", "entryAction")
            btn.clicked.connect(callback)
            guide.addWidget(btn)
            guide.addWidget(_label(help_text, "sheetHint"))
            guide.addSpacing(8)
        guide.addStretch(1)
        guide.addWidget(
            _label("支持开环、PID、LQR 与线性策略训练。\n训练使用独立初态工况评估。", "sheetMeta")
        )
        layout.addLayout(guide, 2)
        self.tour = QFrame()
        self.tour.setObjectName("examplePane")
        tour = QVBoxLayout(self.tour)
        tour.setContentsMargins(28, 20, 28, 20)
        tour.setSpacing(14)
        tour.addStretch()
        tour.addWidget(_label("闭环温控", "panelHeading"))
        tour.addWidget(_label("τ · dx/dt + x = K · u", "plantEquation"))
        tour.addWidget(_label("K = 0.8      τ = 40 s      y = x + 25 °C", "sheetMeta"))
        note = _label(W.THERMAL_HELP, "sheetHint")
        note.setWordWrap(True)
        tour.addWidget(note)
        self.try_demo = _button(W.THERMAL, "focalAction")
        self.try_demo.clicked.connect(self.show_demo)
        tour.addWidget(self.try_demo, 0, Qt.AlignmentFlag.AlignLeft)
        tour.addStretch()
        layout.addWidget(self.tour, 4)
        experiment = QFrame()
        experiment.setObjectName("entryExperiment")
        demo = QVBoxLayout(experiment)
        demo.setContentsMargins(25, 16, 25, 16)
        demo.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(_label("温控实验", "sheetHeading"))
        row.addStretch()
        row.addWidget(_label("交互式建模引导", "sheetMeta"))
        demo.addLayout(row)
        demo.addWidget(_label("加热器 → 惯性温度对象 → 温度传感器", "sheetHint"))
        self.demo_flow = SignalFlow()
        demo.addWidget(self.demo_flow)
        demo.addWidget(_label("τ · dx/dt + x = K · u", "plantEquation"))
        demo.addWidget(_label("y = x + 25 °C     ·     K = 0.8     ·     τ = 40 s", "sheetHint"))
        target = QHBoxLayout()
        target.addWidget(_label("设定温度", "sheetMeta"))
        target.addStretch()
        self.demo_readout = _label("45 °C", "inspectorReading")
        target.addWidget(self.demo_readout)
        demo.addLayout(target)
        self.demo_target = QSlider(Qt.Orientation.Horizontal)
        self.demo_target.setMinimumHeight(22)
        self.demo_flow.activated.connect(lambda _: self.demo_target.setFocus())
        self.demo_target.setRange(30, 70)
        self.demo_target.setValue(45)
        self.demo_target.setAccessibleName("温控实验的目标温度")
        self.demo_target.valueChanged.connect(self._demo_changed)
        demo.addWidget(self.demo_target)
        demo.addWidget(_label("调整目标，再载入模型。运行后可改 PID 参数并比较响应。", "sheetHint"))
        load = _button("载入温控模型", "focalAction")
        load.clicked.connect(self._load_demo)
        demo.addWidget(load)
        demo.addStretch(1)
        self.demo_panel = _RaisedSurface(experiment, self._colors, "ws_canvas")
        layout.addWidget(self.demo_panel, 4)
        self.demo_panel.hide()
        return page

    def show_demo(self) -> None:
        self.tour.hide()
        self.demo_panel.show()
        self.demo_target.setFocus()

    def _demo_changed(self, value: int) -> None:
        self.demo_readout.setText(f"{value} °C")
        self.demo_flow.target = float(value)
        self.demo_flow.pulse()
        self.demo_flow.update()

    def _load_demo(self) -> None:
        self.start_model(
            replace(
                self._template(),
                a=((-0.025,),),
                b=(0.02,),
                output_bias=25.0,
                target=float(self.demo_target.value()),
                dt=1.0,
                steps=300,
                limits=(0.0, 100.0),
                parameters=(1.0, 0.04, 0.0),
            ),
            {"source": "temperature_example"},
        )

    def _edit_node(self, index: int) -> None:
        if self._busy:
            return
        if index == 3:
            self._document()
        else:
            (self.target, self.params, self.limits)[index].setFocus()
            (self.target, self.params, self.limits)[index].selectAll()

    def notify(self, message: str, *, error: bool = False) -> None:
        self.feedback.setObjectName("hint" if error else "sheetMeta")
        self.feedback.setProperty("state", "bad" if error else "")
        self.feedback.style().unpolish(self.feedback)
        self.feedback.style().polish(self.feedback)
        self.feedback.setText(message)

    def set_expert(self, expert: bool) -> None:
        self._expert = expert
        self.equations.setVisible(expert)
        self.source.setVisible(expert)

    def set_theme(self, theme: Theme) -> None:
        self._colors.update(tokens_for(theme))
        for flow in (self.flow, self.demo_flow):
            flow.colors = self._colors
            flow.update()
        surfaces: Iterable[_RaisedSurface] = self.findChildren(_RaisedSurface)
        for surface in surfaces:
            surface.update()
        self.chart.set_theme(theme)

    def _submit_sentence(self) -> None:
        if self.prompt.text().strip() and not self._busy:
            self.sentenceRequested.emit(self.prompt.text().strip())

    def _mode_changed(self) -> None:
        key = str(self.mode.currentData())
        self.param_label.setText(_PARAMS[key])
        self.params.setAccessibleName(_PARAMS[key])
        if not self._populating:
            n = len(self.model.a) if self.model else 1
            defaults = {
                "step": (1.0,),
                "pid": (1.0, 0.1, 0.0),
                "lqr": (1.0,) * (n + 1),
                "train": (1.0, 0.1, 5.0),
            }
            self.params.setText(_numbers(defaults[key]))
            self._edited()

    def _detach_response(self) -> None:
        self._response_is_current = False
        self._pause_replay()
        self.flow.set_sample(None)
        if self.response is not None:
            self.replay_title.setText(T.REPLAY_PREVIOUS)

    def _edited(self) -> None:
        if self._populating or self.model is None:
            return
        self._detach_response()
        self.revision.setText("草稿有改动")
        self.notify("参数已修改，运行后生成新修订。图中保留上次响应。")
        self.flow.mode = str(self.mode.currentData())
        self.flow.update()
        self.changed.emit()

    def _actions(self) -> None:
        for action in (self.new_plant, self.new_tf, self.raw):
            action.setVisible(self.model is not None)
        self.run.setEnabled(self.model is not None and not self._busy)
        self.pin.setEnabled(self.response is not None and not self._busy)
        has_response = self.response is not None and not self._busy
        self.replay_button.setEnabled(has_response)
        self.replay_slider.setEnabled(has_response)
        self.gain.setVisible(bool(self.gain.text()))
        self.metrics.setVisible(bool(self.metrics.text()))
        self.form_widget.setEnabled(self.model is not None and not self._busy)
        self.pages.setEnabled(not self._busy)
        self.history.setEnabled(not self._busy)
        self.propose.setEnabled(bool(self.prompt.text().strip()) and not self._busy)
        for w in (self.new_plant, self.new_tf, self.raw, self.prompt):
            w.setEnabled(not self._busy)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self._pause_replay()
        self._actions()

    def hideEvent(self, event: QHideEvent) -> None:
        self._pause_replay()
        super().hideEvent(event)

    def _set_replay_index(self, index: int) -> None:
        if self.response is None:
            return
        self._replay_index = min(max(index, 0), len(self.response.time) - 1)
        self.chart.set_playhead(self._replay_index)
        if self._response_is_current:
            self.flow.set_sample(self.response, self._replay_index)
        self.replay_readout.setText(
            T.REPLAY_TIME.format(time=self.response.time[self._replay_index])
        )
        with QSignalBlocker(self.replay_slider):
            self.replay_slider.setValue(self._replay_index)

    def _toggle_replay(self) -> None:
        if self.response is None:
            return
        if self._replay_timer.isActive():
            self._pause_replay()
            return
        if self._replay_index >= len(self.response.time) - 1:
            self._set_replay_index(0)
        self._replay_start_index = self._replay_index
        self._replay_elapsed.start()
        self._replay_timer.start()
        self.replay_button.setText(T.REPLAY_PAUSE)

    def _pause_replay(self) -> None:
        self._replay_timer.stop()
        self.replay_button.setText(T.REPLAY_PLAY)

    def _seek_replay(self, index: int) -> None:
        if self.response is None:
            return
        self._pause_replay()
        self._set_replay_index(index)

    def _advance_replay(self) -> None:
        if self.response is None:
            self._pause_replay()
            return
        last_index = len(self.response.time) - 1
        elapsed_steps = self._replay_elapsed.elapsed() * last_index // _REPLAY_DURATION_MS
        index = min(self._replay_start_index + elapsed_steps, last_index)
        if index != self._replay_index:
            self._set_replay_index(index)
        if index == last_index:
            self._pause_replay()

    def _reset_replay(self) -> None:
        self._detach_response()
        self.replay_title.setText(T.REPLAY_TITLE)
        self._replay_index = 0
        self._replay_start_index = 0
        with QSignalBlocker(self.replay_slider):
            self.replay_slider.setRange(0, 0)
        self.replay_slider.setEnabled(False)
        self.replay_readout.setText(T.REPLAY_IDLE)
        self.chart.set_playhead(None)

    def clear(self) -> None:
        self.tour.show()
        self.demo_panel.hide()
        self._reset_replay()
        self.model = self.baseline = self.response = None
        self.snapshot = {}
        self._baseline_revision = self._result_revision = ""
        self.chart.set_response(None)
        self.pages.setCurrentIndex(0)
        self.prompt.clear()
        self.plant.setText("选择一阶对象，或输入传递函数。")
        self.metrics.setText("")
        self.gain.clear()
        self.revision.setText("空模型")
        self.notify(
            "能力范围  连续线性单输入单输出 · 1–8 阶 · 无直接通路及纯滞后 · 策略训练最多 4 阶"
        )
        self.form_widget.hide()
        self._actions()

    @staticmethod
    def _template() -> DynamicModel:
        return DynamicModel(
            ((-0.1,),),
            (0.1,),
            (1.0,),
            (0.0,),
            0.0,
            1.0,
            0.1,
            300,
            (-5.0, 5.0),
            "pid",
            (2.0, 0.25, 0.0),
        )

    def _first_order(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("建立一阶对象")
        layout = QFormLayout(dialog)
        layout.addRow(QLabel("τ·dx/dt + x = K·u，输出 y = x + 偏置"))
        entries = []
        for title, default in (
            ("静态增益 K", "0.8"),
            ("时间常数 τ / s", "40"),
            ("初始输出 / 偏置", "25"),
            ("目标输出", "45"),
        ):
            field = QLineEdit(default)
            layout.addRow(title, field)
            entries.append(field)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        layout.addRow(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if not dialog.exec():
            return
        try:
            gain, tau, bias, target = (float(f.text()) for f in entries)
            if tau <= 0:
                raise ValueError("时间常数须大于零")
            m = replace(
                self._template(),
                a=((-1 / tau,),),
                b=(gain / tau,),
                output_bias=bias,
                target=target,
                steps=300,
                dt=tau / 40,
                limits=(0.0, 100.0),
                parameters=(1.0, 0.04, 0.0),
            )
            self.start_model(DynamicModel.parse(m.document()), {"source": "first_order"})
        except (ValueError, OverflowError) as exc:
            self.feedback.setText(str(exc))

    def _transfer(self) -> None:
        text, ok = QInputDialog.getMultiLineText(
            self, "建立传递函数", "降幂排列；第一行分子，第二行分母", "1\n1, 2, 1"
        )
        if not ok:
            return
        try:
            numerator, denominator = text.strip().splitlines()
            a, b, c = transfer_plant(_vector(numerator), _vector(denominator))
            self.start_model(
                replace(self._template(), a=a, b=b, c=c, x0=(0.0,) * len(a)),
                {"source": "transfer_function"},
            )
        except (ValueError, OverflowError) as exc:
            self.feedback.setText(str(exc))

    def _document(self) -> None:
        try:
            current = self.current_model() if self.model else self._template()
        except ValueError as exc:
            self.feedback.setText(str(exc))
            return
        text, ok = QInputDialog.getMultiLineText(
            self,
            "编辑状态空间模型",
            "dx/dt = Ax + Bu，y = Cx + 偏置",
            json.dumps(current.document(), ensure_ascii=False, indent=2),
        )
        if ok:
            try:
                model = DynamicModel.parse(json.loads(text))
                if self.model is None:
                    self.start_model(model, {"source": "document"})
                elif model != self.model:
                    self.install(model, self.child("document"))
                    self._edited()
            except (ValueError, OverflowError, RecursionError) as exc:
                self.feedback.setText(str(exc))

    def child(self, source: str) -> JsonObject:
        return {
            "revision_id": new_id("rev"),
            "parent_revision_id": self.snapshot.get("revision_id"),
            "source": source,
        }

    def start_model(self, model: DynamicModel, metadata: JsonObject) -> None:
        self._reset_replay()
        self.baseline = self.response = None
        self._baseline_revision = self._result_revision = ""
        self.chart.set_response(None)
        self.metrics.clear()
        self.install(
            model,
            {
                "revision_id": new_id("rev"),
                "parent_revision_id": self.snapshot.get("revision_id"),
                **metadata,
            },
        )

        self.created.emit()

    def install(self, model: DynamicModel, snapshot: JsonObject) -> None:
        self.model, self.snapshot = model, dict(snapshot)
        if self.response is not None:
            self._detach_response()
        self.pages.setCurrentIndex(1)
        self.form_widget.show()
        self._populating = True
        self.mode.setCurrentIndex(self.mode.findData(model.mode))
        self._mode_changed()
        for field, value in (
            (self.target, str(model.target)),
            (self.params, _numbers(model.parameters)),
            (self.limits, _numbers(model.limits)),
            (self.steps, str(model.steps)),
            (self.dt, str(model.dt)),
            (self.x0, _numbers(model.x0)),
        ):
            field.setText(value)
        self._populating = False
        self.plant.setText(
            f"{len(model.a)} 阶状态空间    dx/dt = Ax + Bu\ny = Cx + {model.output_bias:g}"
        )
        self.equations.setPlainText(
            "A = "
            + str([list(row) for row in model.a])
            + "\nB = "
            + str(list(model.b))
            + "\nC = "
            + str(list(model.c))
        )
        self.set_expert(self._expert)
        self.flow.mode = model.mode
        self.flow.target = model.target
        self.flow.update()
        self.flow.pulse()
        prefix = "示例试算 · " if snapshot.get("skill") or snapshot.get("assumptions") else ""
        self.revision.setText(prefix + "修订  " + str(snapshot.get("revision_id", ""))[-8:])
        self.notify("调整左侧参数，再运行仿真；点击信号模块可定位对应参数。")
        self.gain.clear()
        self._actions()
        self.changed.emit()

    def current_model(self) -> DynamicModel:
        if self.model is None:
            raise ValueError("请先建立动态对象")
        doc = self.model.document()
        doc.update(
            mode=str(self.mode.currentData()),
            target=float(self.target.text()),
            limits=cast(JsonValue, _vector(self.limits.text())),
            dt=float(self.dt.text()),
            steps=int(self.steps.text()),
            parameters=cast(JsonValue, _vector(self.params.text())),
            x0=cast(JsonValue, _vector(self.x0.text())),
        )
        return DynamicModel.parse(doc)

    def display(self, response: TimeResponse) -> None:
        self._reset_replay()
        self.response = response
        self._response_is_current = True
        self._result_revision = str(self.snapshot.get("revision_id", ""))[-8:]
        self.chart.set_response(response, self.baseline)
        self.replay_slider.setRange(0, len(response.time) - 1)
        if self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self._set_replay_index(0)
            self._toggle_replay()
        else:
            self._set_replay_index(len(response.time) - 1)
        scores = response.scores
        summary = []
        for key, title in (
            ("final_error", "末端误差"),
            ("overshoot", "超调量"),
            ("settling_time", "2% 调节时间"),
            ("train_cost", "训练代价"),
            ("validation_before", "独立评估 / 初始"),
            ("validation_cost", "训练后"),
        ):
            if key in scores:
                summary.append(
                    f"{title}  {scores[key]:.4g}" + (" s" if key == "settling_time" else "")
                )
        self.metrics.setText("     ".join(summary))
        self.notify(
            "本次响应  "
            + self._result_revision
            + ("    ·    基线  " + self._baseline_revision if self.baseline else "")
        )
        if response.gain:
            self.gain.setText("反馈增益 K = " + ", ".join(f"{v:.5g}" for v in response.gain))
        else:
            self.gain.clear()
        self._actions()

    def _pin(self) -> None:
        if self.response is not None:
            self.baseline = self.response
            self._baseline_revision = self._result_revision
            self.chart.set_response(self.response, self.baseline)
            self.chart.set_playhead(self._replay_index)
            self.feedback.setText(
                f"已固定修订 {self._baseline_revision} 的响应；下一次运行将叠加比较。"
            )
