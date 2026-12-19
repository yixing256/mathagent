"""Native shared modeling workspace. Both layouts retain the same live editor and project."""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import cast

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QItemSelectionModel,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QAction,
    QBrush,
    QCloseEvent,
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QBoxLayout,
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.documents import Documents
from mathagent.app.i18n import workspace as W
from mathagent.app.i18n import zh_CN as T
from mathagent.app.main_window import MainWindow
from mathagent.app.viewmodels.workbench_vm import Mode, Theme
from mathagent.app.views.about_view import AboutView
from mathagent.app.views.ai_view import AiView
from mathagent.app.views.datasets import DataView
from mathagent.app.views.dynamics_view import DynamicsView
from mathagent.app.views.library import Compare, Library
from mathagent.app.views.model_view import ModelView, TableSetup
from mathagent.app.views.orbit import Orbit, SkyBand
from mathagent.app.views.overlay import Assistant
from mathagent.app.views.provider_view import ModelPicker, ProviderPanel, saved_connection
from mathagent.app.views.results_view import ResultsView
from mathagent.app.views.studio import Studio
from mathagent.core.contracts import JsonObject, new_id
from mathagent.core.dynamic_types import DynamicModel, TimeResponse
from mathagent.core.lp_types import Constraint, Problem, Variable
from mathagent.services.model_codec import AnySolution, Model, decode_model, decode_solution
from mathagent.services.model_script import ScriptModel, parse_script
from mathagent.services.modeling import ModelProposal, restore_request
from mathagent.services.project_file import ProjectFile
from mathagent.services.project_store import ProjectStore
from mathagent.services.providers import Connection
from mathagent.services.resources import tokens_for
from mathagent.services.script_assistant import generate_script
from mathagent.services.solve_service import SolveRequest, production_request

_PUMPS = (Variable("A泵", "m³/h", 0, 40), Variable("B泵", "m³/h", 0, 30))
_ENERGY = (0.25, 0.5)


class PumpSchematic(QWidget):
    """Capacity and specific energy for the two branches of the station."""

    def __init__(self) -> None:
        super().__init__()
        self.colors = tokens_for("light")
        self.setMinimumSize(216, 78)
        self.setAccessibleName("A泵上限40立方米每小时，B泵上限30立方米每小时")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(QFont("Microsoft YaHei UI", 9))
        for row, (pump, energy) in enumerate(zip(_PUMPS, _ENERGY, strict=True)):
            y = 18 + row * 38
            painter.setPen(QPen(QColor(self.colors["ws_accent"]), 1.6))
            painter.drawLine(5, y, 19, y)
            painter.drawEllipse(QPointF(29, y), 10, 10)
            painter.drawLine(23, y + 6, 34, y - 5)
            painter.drawLine(34, y - 5, 34, y + 1)
            painter.drawLine(39, y, 49, y)
            painter.setPen(QColor(self.colors["ws_ink"]))
            painter.drawText(
                QPointF(55, y + 1),
                f"{pump.id}     {pump.upper:g} m³/h" if pump.upper is not None else pump.id,
            )
            painter.setPen(QColor(self.colors["ws_muted"]))
            painter.drawText(QPointF(55, y + 16), f"单位电耗    {energy:.2f} kWh/m³")
        painter.end()


def _label(value: str, role: str) -> QLabel:
    label = QLabel(value)
    label.setObjectName(role)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _button(value: str, role: str, action: Callable[[], None]) -> QPushButton:
    button = QPushButton(value)
    button.setObjectName(role)
    button.clicked.connect(action)
    return button


_PANES = {
    "studio": "模型搭建",
    "dynamics": "动态仿真",
    "model": "线性表格",
    "import": "数据工作区",
    "templates": "模板库",
    "run": "运行记录",
    "compare": "运行对比",
    "ai": "结果解读",
    "providers": "模型管理",
    "about": "关于",
    "guide": "使用指南",
}


class ToolButton(QPushButton):
    """Vertical label beneath the icon with native focus, selection and keyboard handling."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.setObjectName("workspaceTool")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(74, 53)

    def paintEvent(self, event: QPaintEvent) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        painter = QPainter(self)
        self.style().drawControl(QStyle.ControlElement.CE_PushButtonBevel, option, painter, self)
        state = QIcon.State.On if self.isChecked() else QIcon.State.Off
        self.icon().paint(
            painter, 26, 5, 22, 22, Qt.AlignmentFlag.AlignCenter, QIcon.Mode.Normal, state
        )
        painter.setPen(self.palette().buttonText().color())
        painter.drawText(0, 28, self.width(), 20, Qt.AlignmentFlag.AlignCenter, self.text())
        painter.end()


def _rail_icon(glyph: str, color: str) -> QIcon:
    """Use the Windows system icon font at device-independent size."""
    pixmap = QPixmap(36, 36)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setPen(QColor(color))
    font = QFont("Segoe MDL2 Assets")
    font.setPixelSize(27)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def _model_icon(colors: dict[str, str]) -> QIcon:
    pixmap = QPixmap(36, 36)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    for x, y, size, color in ((14, 20, 14, "ws_accent"), (27, 8, 7, "ws_orbit")):
        path = QPainterPath(QPointF(x, y - size))
        for dx, dy in ((size, 0), (0, size), (-size, 0), (0, -size)):
            path.quadTo(x, y, x + dx, y + dy)
        painter.fillPath(path, QColor(colors[color]))
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class CapacityPlot(QWidget):
    """Draw the example's two quantity bounds clipped by its editable capacity."""

    def __init__(self) -> None:
        super().__init__()
        self.power = 20.0
        self.upper = (40.0, 30.0)
        self._painted_upper = self.upper
        self._from_upper = self.upper
        self._bounds_motion = QVariantAnimation(self)
        self._bounds_motion.setDuration(190)
        self._bounds_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._bounds_motion.setStartValue(0.0)
        self._bounds_motion.setEndValue(1.0)
        self._bounds_motion.valueChanged.connect(self._paint_bounds)
        self.energy = _ENERGY
        self.last_flow: tuple[float, float] | None = None
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(210)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.valueChanged.connect(self._show_power)
        self.colors = tokens_for("light")
        self.setMinimumSize(265, 244)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._probe: QPointF | None = None
        self.setAccessibleName("供水流量可行域，横轴为 A 泵，纵轴为 B 泵，单位为立方米每小时")

    def set_power(self, power: float, animate: bool) -> None:
        self.motion.stop()
        if (
            animate
            and self.isVisible()
            and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate)
        ):
            self.motion.setStartValue(float(self.power))
            self.motion.setEndValue(float(power))
            self.motion.start()
        else:
            self._show_power(power)

    def _show_power(self, value: float) -> None:
        self.power = float(value)
        self.update()

    def set_bounds(self, a: float, b: float, *, animate: bool) -> None:
        if self.upper == (a, b):
            return
        self._bounds_motion.stop()
        self._from_upper = self._painted_upper
        self.upper = a, b
        if animate and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self._bounds_motion.start()
        else:
            self._paint_bounds(1)

    def _paint_bounds(self, progress: float) -> None:
        a, b = self._from_upper
        self._painted_upper = (
            a + (self.upper[0] - a) * progress,
            b + (self.upper[1] - b) * progress,
        )
        self.update()

    def _axes(self) -> tuple[float, float, float, float]:
        y0 = float(self.height() - 50)
        return 45.0, y0, (self.width() - 94) / 3.15, (y0 - 51) / 3.35

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._probe = event.position()
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        self._probe = None
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = self.colors
        surface = QPainterPath()
        surface.addRoundedRect(QRectF(self.rect()), 17, 17)
        p.fillPath(surface, QColor(colors["ws_plot"]))
        p.setClipPath(surface)
        # Preserve axis scales across small edits so a moving bound remains visible.
        upper_a, upper_b = self._painted_upper
        x_step = max(20.0, upper_a / 2)
        y_step = max(10.0, upper_b / 3)
        max_x = upper_a / x_step
        max_y = upper_b / y_step
        cost_x = self.energy[0] * x_step
        cost_y = self.energy[1] * y_step
        # Clip the budget line to the viewport before constructing drawing coordinates.
        left_y = min(3.5, self.power / cost_y)
        start_x = max(0.0, (self.power - left_y * cost_y) / cost_x)
        end_x = min(3.3, self.power / cost_x)
        end_y = max(0.0, (self.power - end_x * cost_x) / cost_y)
        x0, y0, sx, sy = self._axes()

        def point(x: float, y: float) -> QPointF:
            return QPointF(x0 + sx * x, y0 - sy * y)

        def pen(key: str, width: float = 1) -> QPen:
            return QPen(QColor(colors[key]), width)

        p.setFont(QFont("Microsoft YaHei UI", 10))
        p.setPen(pen("ws_axis"))
        p.drawText(QPointF(16, 24), "流量可行域   /   m³/h")
        p.setFont(QFont("Microsoft YaHei UI", 9))
        p.setPen(pen("ws_limit", 2))
        p.drawLine(QPointF(self.width() - 108, 20), QPointF(self.width() - 88, 20))
        p.drawText(QPointF(self.width() - 81, 24), "功率边界")
        p.setFont(QFont("Consolas", 9))
        for n in range(4):
            p.setPen(pen("ws_plot_grid"))
            p.drawLine(point(n, 0), point(n, 3.4))
            p.drawLine(point(0, n), point(3.1, n))
            p.setPen(pen("ws_axis"))
            p.drawText(point(n, 0) + QPointF(-3, 16), f"{n * x_step:g}")
            if n:
                p.drawText(point(0, n) + QPointF(-23, 4), f"{n * y_step:g}")
        limits = QPainterPath()
        limits.addRect(QRectF(point(0, max_y), point(max_x, 0)))
        capacity = QPainterPath()
        capacity.moveTo(point(0, 0))
        capacity.lineTo(point(end_x, 0))
        capacity.lineTo(point(end_x, min(3.5, end_y)))
        capacity.lineTo(point(min(start_x, 3.3), left_y))
        capacity.lineTo(point(0, left_y))
        capacity.closeSubpath()
        region = limits.intersected(capacity)
        tint = QColor(colors["ws_trace"])
        tint.setAlpha(55)
        p.setBrush(QBrush(tint))
        p.setPen(pen("ws_trace", 1.7))
        p.drawPath(region)
        p.save()
        p.setClipRect(QRectF(point(0, 3.35), point(3.15, 0)))
        p.setPen(pen("ws_limit", 1.7))
        if start_x <= end_x:
            p.drawLine(point(start_x, left_y), point(end_x, end_y))
        p.setBrush(QBrush(QColor(colors["ws_trace"])))
        p.setPen(pen("ws_plot", 1))
        outline = region.toFillPolygon()
        for index in range(outline.size()):
            p.drawEllipse(outline.at(index), 3.5, 3.5)
        p.restore()
        p.setFont(QFont("Microsoft YaHei UI", 9))
        p.setPen(pen("ws_axis"))
        p.drawText(QPointF(12, 54), "B 泵")
        p.drawText(QPointF(self.width() - 40, y0 + 14), "A 泵")
        note = "移动指针查看两路流量"
        if self.last_flow is not None:
            a, b = self.last_flow
            mark = point(a / x_step, b / y_step)
            p.setBrush(QBrush(QColor(colors["ws_plot"])))
            p.setPen(pen("ws_axis", 2))
            p.drawEllipse(mark, 5, 5)
            note = f"○  上次求解    A 泵 {a:g}   ·   B 泵 {b:g} m³/h"
        if self._probe is not None:
            x, y = (self._probe.x() - x0) / sx, (y0 - self._probe.y()) / sy
            if 0 <= x <= 3.15 and 0 <= y <= 3.35:
                p.setPen(QPen(QColor(colors["ws_axis"]), 1, Qt.PenStyle.DotLine))
                p.drawLine(point(x, 0), self._probe)
                p.drawLine(point(0, y), self._probe)
                state = (
                    "可行"
                    if x <= max_x and y <= max_y and cost_x * x + cost_y * y <= self.power
                    else "超出约束"
                )
                note = f"A 泵 {x_step*x:.1f} m³/h     B 泵 {y_step*y:.1f} m³/h     {state}"
        p.setPen(pen("ws_axis"))
        p.drawText(QPointF(16, self.height() - 10), note)
        p.end()


class WorkspaceModel(ModelView):
    """One set of editable table models with a collapsible source description."""

    def __init__(self) -> None:
        super().__init__()
        root = cast(QVBoxLayout, self.layout())
        prompt = cast(QFrame, self._sentence.parentWidget())
        prompt.setObjectName("problemComposer")
        title = cast(QLabel | None, prompt.findChild(QLabel, "cardTitle"))
        if title is not None:
            title.setText("问题描述")
            title.setObjectName("sheetHeading")
        self._sentence.setPlaceholderText("描述设计目标、已知条件和参数范围。")
        self._sentence.setFixedHeight(62)
        self._sentence.setAccessibleName("问题描述")
        self._generate.setToolTip("建模并求解  ·  Ctrl+Enter")
        prompt_layout = cast(QVBoxLayout, prompt.layout())
        scope = cast(QLabel, prompt.findChild(QLabel, "hint"))
        scope.hide()
        self._scope_button = QPushButton("连续线性规划  ·  查看能力范围")
        self._scope_button.setObjectName("scopeButton")
        self._scope_button.setCheckable(True)
        self._scope_button.toggled.connect(scope.setVisible)
        actions = cast(QHBoxLayout, prompt_layout.itemAt(2).layout())
        actions.addWidget(self._scope_button)
        self._generate.setObjectName("focalAction")
        self._example.setObjectName("focalAction")
        self._example.setText("载入当前工况")
        self._example.clicked.disconnect()
        self._example.clicked.connect(self._load_preview)
        self._fold = _button("问题描述", "disclosure", self._toggle_description)
        self._prompt = prompt
        prompt.hide()
        root.insertWidget(0, self._fold)
        self._fold.hide()
        self._editor.setObjectName("workspacePaper")
        self.new_table = QPushButton("新建空白表格")
        self.resize_table = QPushButton("调整规模")
        for button in (self.resize_table, self.new_table):
            button.setObjectName("quietAction")
            self._editor_header.addWidget(button)
        self._editor_header.insertWidget(1, _label("双击编辑  ·  边界留空表示不限", "sheetHint"))
        self._con_table.setToolTip("每行一条约束，双击关系选择 ≤、≥ 或 =，最后一列填写右端值。")
        for table in (self._var_table, self._con_table):
            table.setObjectName("sheetTable")
            table.setShowGrid(False)
            table.setAlternatingRowColors(True)
            table.verticalHeader().setDefaultSectionSize(30)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._revision.setObjectName("sheetMeta")
        root.removeWidget(self._editor)
        self._model_sheet = QWidget()
        self._sheet_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self._model_sheet)
        self._sheet_layout.setContentsMargins(0, 0, 0, 0)
        self._sheet_layout.setSpacing(10)
        self._draft_plot = CapacityPlot()
        self._draft_plot.setMinimumSize(286, 174)
        self._sheet_layout.addWidget(self._editor, 3)
        self._sheet_layout.addWidget(self._draft_plot, 2)
        root.insertWidget(root.count() - 1, self._model_sheet)
        self._model_sheet.hide()
        self.starts = QFrame()
        self.starts.setObjectName("workspacePaper")
        start = QVBoxLayout(self.starts)
        start.setContentsMargins(20, 18, 20, 18)
        start.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(_label(W.TABLE_START, "panelHeading"))
        heading.addStretch()
        self.blank = QPushButton("新建空白表格")
        self.blank.setObjectName("focalAction")
        heading.addWidget(self.blank)
        start.addLayout(heading)
        start.addWidget(_label(W.TABLE_HINT, "sheetHint"))
        choices = QHBoxLayout()
        self.production = QPushButton(W.PRODUCTION)
        self.pump = QPushButton(W.PUMP)
        self.from_csv = QPushButton(W.CSV)
        for option, (formula, hint) in zip(
            (self.production, self.pump, self.from_csv), W.START_OPTIONS, strict=True
        ):
            option.setObjectName("entryAction")
            column = QVBoxLayout()
            column.addWidget(_label(formula, "shortcutKey"))
            column.addWidget(_label(hint, "sheetHint"))
            column.addWidget(option)
            choices.addLayout(column, 1)
        start.addLayout(choices)
        root.insertWidget(root.count() - 1, self.starts)
        self._preview = self._build_preview()
        self._preview.hide()
        root.insertWidget(root.count() - 1, self._preview)
        self.set_modeling_message("")

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_plot"):
            self._fit_sheet()

    def _fit_sheet(self) -> None:
        empty = self.model_shape == (0, 0)
        inset = max(0, (self.width() - 1180) // 2) if empty else 0
        top = min(40, max(0, (self.height() - 620) // 6)) if empty else 0
        cast(QVBoxLayout, self.layout()).setContentsMargins(inset, top, inset, 0)
        plot_height = max(244, min(414, self.height() - 352))
        self._plot.setMinimumHeight(plot_height)
        self._preview.setMinimumHeight(plot_height + 34)
        wide = self.width() >= 1140
        self._sheet_layout.setDirection(
            QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        )
        self._draft_plot.setMinimumHeight(290 if wide else 174)

    def refresh_draft_plot(self) -> None:
        was_visible = self._draft_plot.isVisible()
        self._draft_plot.hide()
        baseline = self._baseline
        if self.model_shape != (2, 1) or baseline is None:
            return
        if [(v.id, v.unit) for v in baseline.variables] != [(v.id, v.unit) for v in _PUMPS]:
            return
        request, _ = self.to_request()
        if (
            request is None
            or request.constraints[0].sense != "<="
            or request.constraints[0].unit != "kW"
        ):
            return
        a, b = request.variables
        if a.lower != 0 or b.lower != 0 or a.upper is None or b.upper is None:
            return
        unit_a, unit_b = request.matrix[0]
        power = request.rhs[0]
        if min(unit_a, unit_b, a.upper, b.upper) <= 0 or power < 0:
            return
        if not all(
            math.isfinite(n)
            for n in (
                unit_a * max(20, a.upper),
                unit_b * max(10, b.upper),
                3 * a.upper,
                3 * b.upper,
            )
        ):
            return
        self._draft_plot.set_bounds(a.upper, b.upper, animate=was_visible)
        self._draft_plot.energy = unit_a, unit_b
        self._draft_plot.show()
        self._draft_plot.set_power(power, animate=True)

    def _update_revision(self) -> None:
        super()._update_revision()
        full = self._revision.text()
        self._revision.setToolTip(full)
        if self.revision_id.startswith("rev-"):
            self._revision.setText(full.replace(self.revision_id, self.revision_id[4:12]))

    def _build_preview(self) -> QFrame:
        sheet = QFrame()
        sheet.setObjectName("experimentBench")
        row = QHBoxLayout(sheet)
        row.setContentsMargins(20, 16, 16, 16)
        row.setSpacing(34)
        controls = QVBoxLayout()
        controls.setSpacing(8)
        controls.addWidget(_label("双泵供水设计", "experimentTitle"))
        assumption = _label("工况示例 · 按固定单位电耗估算最大供水量。", "sheetHint")
        assumption.setWordWrap(True)
        controls.addWidget(assumption)
        self._schematic = PumpSchematic()
        controls.addWidget(self._schematic)
        controls.addStretch(1)
        self._capacity_label = _label("", "powerReadout")
        controls.addWidget(self._capacity_label)
        self._power_limit = QSlider(Qt.Orientation.Horizontal)
        self._power_limit.setRange(5, 25)
        self._power_limit.setValue(20)
        self._power_limit.setAccessibleName("泵站可用功率，千瓦")
        controls.addWidget(self._power_limit)
        controls.addSpacing(8)
        controls.addWidget(self._example, alignment=Qt.AlignmentFlag.AlignLeft)
        self._plot = CapacityPlot()
        self._power_limit.valueChanged.connect(self._update_capacity)
        self._update_capacity(self._power_limit.value())
        row.addLayout(controls, 1)
        row.addWidget(self._plot, 3)
        return sheet

    def _update_capacity(self, power: int) -> None:
        self._plot.set_power(power, animate=not self._power_limit.isSliderDown())
        self._capacity_label.setText(f"功率上限     {power} kW")

    def _load_preview(self) -> None:
        self.set_model_request(
            SolveRequest(
                variables=_PUMPS,
                constraints=(Constraint("可用功率", "<=", "kW"),),
                objective=(1, 1),
                objective_unit="m³/h",
                matrix=(_ENERGY,),
                rhs=(float(self._power_limit.value()),),
            )
        )

    def _toggle_description(self) -> None:
        expanded = self._prompt.isHidden()
        self._prompt.setVisible(expanded)
        self._fold.setText("收起问题描述" if expanded else self._summary())
        if expanded:
            self._sentence.setFocus()

    def _summary(self) -> str:
        sentence = " ".join(self._sentence.toPlainText().split())
        return "问题描述   ›   " + (
            sentence[:32] + ("…" if len(sentence) > 32 else "") if sentence else "展开编辑"
        )

    def clear_model(self) -> None:
        super().clear_model()
        if hasattr(self, "_fold"):
            self._fold.hide()
            self._prompt.hide()
            self._preview.hide()
            self.starts.show()
            self._model_sheet.hide()
            self._power_limit.setValue(20)
            self._fit_sheet()

    def set_model_request(self, request: SolveRequest, revision_id: str = "") -> None:
        super().set_model_request(request, revision_id)
        self._fold.setText(self._summary())
        self._fold.hide()
        self._prompt.hide()
        self._preview.hide()
        self.starts.hide()
        self._model_sheet.show()
        self._fit_sheet()
        for table in (self._var_table, self._con_table):
            count = table.model().rowCount()
            table.setMinimumHeight(68 if count == 1 else 98)
            table.setMaximumHeight(38 + 30 * min(9, max(1, count)) + 16)
            table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            header = table.horizontalHeader()
            sizing = (
                QHeaderView.ResizeMode.Stretch
                if header.count() <= 7
                else QHeaderView.ResizeMode.Interactive
            )
            header.setSectionResizeMode(sizing)
        self._var_table.selectRow(0)

    def set_modeling_message(self, text: str) -> None:
        super().set_modeling_message("" if text == T.MODEL_EMPTY else text)


class ViewSelector(QFrame):
    """Slide one selection surface underneath two native keyboard-accessible buttons."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("modeStrip")
        self._current: QPushButton | None = None
        self._thumb = QFrame(self)
        self._thumb.setObjectName("selectedView")
        self._thumb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._thumb.hide()
        self._slide = QPropertyAnimation(self._thumb, b"geometry", self)
        self._slide.setDuration(175)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)

    def select(self, button: QPushButton) -> None:
        if self._current is button:
            return
        animate = self._current is not None and self.isVisible()
        self._current = button
        self._slide.stop()
        self._thumb.show()
        self._thumb.lower()
        if animate and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self._slide.setStartValue(self._thumb.geometry())
            self._slide.setEndValue(button.geometry())
            self._slide.start()
        else:
            self._thumb.setGeometry(button.geometry())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._current is not None:
            self._slide.stop()
            self._thumb.setGeometry(self._current.geometry())


class WorkspaceWindow(MainWindow):
    """Use the existing project/solver lifecycle with a task-first desktop layout."""

    def _build(self) -> None:
        self.setObjectName("workspaceShell")
        self._project_name = "未命名工程"
        self._dynamic_job = False
        self._studio_job = False
        self._submitted_revision: tuple[str, int] | None = None
        self.setWindowTitle("未命名工程 · MathAgent")
        self._project_menu = self.menuBar().addMenu("工程")
        self._project_menu.addAction("新建工程…", lambda: self._choose_project(create=True))
        self._project_menu.addAction("打开工程…", lambda: self._choose_project(create=False))
        self._project_menu.addAction("载入所选运行的模型", self._restore_selected_model)
        self._production_example = QAction("载入排产示例", self)
        self._production_example.triggered.connect(self._load_production)
        self._project_menu.addAction("模型与供应商", self._configure)
        views_menu = self.menuBar().addMenu("视图")
        for mode, name in (("pub", "简洁视图"), ("pro", "专业视图")):
            action = QAction(name, self)
            action.setData(mode)
            action.triggered.connect(lambda _checked=False, a=action: self._set_layout(a.data()))
            views_menu.addAction(action)
        views_menu.addSeparator()
        views_menu.addAction("切换明暗主题", self._toggle_theme)
        self._motion = views_menu.addAction("莫比乌斯环动画")
        self._motion.setCheckable(True)
        self._motion.setChecked(bool(self._settings.value("view/orbit", True, type=bool)))
        self._quiet_charts = views_menu.addAction("读图时暂停小环")
        self._quiet_charts.setCheckable(True)
        self._quiet_charts.setChecked(
            bool(self._settings.value("view/quietCharts", False, type=bool))
        )

        body = QWidget()
        body.setObjectName("bodySurface")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._header())
        self._stack = QStackedWidget()
        self._studio = Studio(self._settings)
        rail = self._tool_rail()
        helpers = self.menuBar().addMenu("工具")
        for key in ("dynamics", "model", "import", "about"):
            helpers.addAction(_PANES[key], self._tabs[key].click)
        helpers.addAction("模型与供应商", self._configure)
        guide_action = self.menuBar().addAction("使用指南")
        guide_action.setShortcut("F1")
        guide_action.triggered.connect(lambda: self._switch_pane("guide"))
        self._studio.examples.addSeparator()
        self._studio.examples.addAction(self._production_example)
        self._pump_action = QAction("双泵供水 · 交互演示", self)
        self._thermal_action = QAction("温控实验 · 交互演示", self)
        self._pump_action.triggered.connect(self._show_pump)
        self._thermal_action.triggered.connect(self._show_thermal)
        self._studio.examples.addActions([self._pump_action, self._thermal_action])
        self._dynamics = DynamicsView()
        self._model_view = WorkspaceModel()
        self.data_view = DataView()
        self._import_view = self.data_view
        self._results_view = ResultsView()
        self._ai_view = AiView()
        self._ai_view._protocol.hide()
        self._ai_view._model.hide()
        self._providers = ProviderPanel(self._settings, self)
        self._return_to = "studio"
        self._about_view = AboutView()
        self.templates = Library(self)
        self.guide = Library(self, True)
        self.compare = Compare(self)
        for key, widget in (
            ("studio", self._studio),
            ("dynamics", self._dynamics),
            ("model", self._model_view),
            ("import", self.data_view),
            ("run", self._results_view),
            ("ai", self._ai_view),
            ("providers", self._providers),
            ("about", self._about_view),
            ("templates", self.templates),
            ("guide", self.guide),
            ("compare", self.compare),
        ):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            if key == "run":
                self._run_split = QSplitter()
                self._run_split.addWidget(widget)
                scroll.setWidget(self._run_split)
            else:
                scroll.setWidget(widget)
            self._pane_index[key] = self._stack.addWidget(scroll)
        page = QHBoxLayout()
        page.setContentsMargins(0, 0, 14, 0)
        page.setSpacing(12)
        page.addWidget(rail)
        self._stack.setContentsMargins(0, 8, 0, 10)
        page.addWidget(self._stack, 1)
        page.addWidget(self._inspector())
        layout.addLayout(page, 1)
        self.setCentralWidget(body)
        bar = QStatusBar()
        bar.setObjectName("workspaceStatus")
        self.setStatusBar(bar)
        self._chip_model = _label("", "sheetMeta")
        self._chip_runs = _label("", "sheetMeta")
        self._chip_status = _label("", "sheetMeta")
        self._project_label = _label(self._project_name, "sheetMeta")
        bar.addWidget(self._project_label)
        bar.addPermanentWidget(self._chip_model)
        bar.addPermanentWidget(self._chip_runs)
        bar.addPermanentWidget(self._chip_status)
        self._observed_selection: QItemSelectionModel | None = None
        self._switch_pane("studio")
        self._update_chips()
        self.docs = Documents(self)
        self.data_view.docs = self.docs
        self._head_layout.insertWidget(4, self.docs.picker)
        self._tabs["guide"].hide()
        self._tabs["guide"].setShortcut(QKeySequence())
        self._tabs["ai"].hide()
        self._tabs["ai"].setShortcut(QKeySequence())
        self._results_view._explain.setText("询问助手")
        self._run_split.insertWidget(0, self.docs.tree)
        self._run_split.setStretchFactor(1, 1)
        self.review: Assistant = Assistant(self)
        self.compare.b.currentIndexChanged.connect(
            lambda: self.review.sync() if self._vm.pane == "compare" else None
        )

    def _tool_rail(self) -> QFrame:
        rail = QFrame()
        rail.setObjectName("projectRail")
        column = QVBoxLayout(rail)
        column.setContentsMargins(7, 10, 7, 10)
        column.setSpacing(5)
        self._group = QButtonGroup(rail)
        for index, (key, name) in enumerate(_PANES.items(), 1):
            if key == "providers":
                column.addStretch()
            btn = ToolButton(name)
            btn.setShortcut(QKeySequence(f"Alt+{index}"))
            btn.setToolTip(f"{name}    Alt+{index}")
            btn.clicked.connect(lambda _checked=False, k=key: self._switch_pane(k))
            self._group.addButton(btn)
            self._tabs[key] = btn
            column.addWidget(btn)
        return rail

    def _header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("workspaceHeader")
        row = QHBoxLayout(header)
        self._head_layout = row
        row.setContentsMargins(16, 8, 14, 8)
        row.setSpacing(5)
        self._dock = QWidget()
        self._dock.setFixedSize(44, 32)
        row.addWidget(self._dock)
        self._mark = Orbit(compact=True)
        self._mark.setParent(self._dock)
        self._mark.setGeometry(self._dock.rect())
        self._shrink = QPropertyAnimation(self._mark, b"geometry", self)
        self._shrink.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._shrink.setDuration(360)
        self._shrink.finished.connect(self._finish_shrink)
        row.addWidget(_label("MathAgent", "railBrand"))
        row.addSpacing(12)
        self._pane_title = _label("", "workspaceTitle")
        row.addWidget(self._pane_title)
        self._sky = SkyBand()
        row.addWidget(self._sky, 1)
        self._picker = ModelPicker(self._settings, self)
        self._model_button = QPushButton()
        self._model_button.setAccessibleName("切换 AI 模型")
        self._model_button.setObjectName("modelPicker")
        self._model_button.setMenu(self._picker)
        self._model_button.setMinimumWidth(170)
        row.addWidget(self._model_button)
        row.addSpacing(12)
        group = ViewSelector()
        self._view_selector = group
        strip = QHBoxLayout(group)
        strip.setContentsMargins(2, 2, 2, 2)
        strip.setSpacing(0)
        self._layout_buttons: dict[Mode, QPushButton] = {}
        for mode, name in (("pub", "简洁"), ("pro", "专业")):
            key = cast(Mode, mode)
            btn = QPushButton(name)
            btn.setObjectName("modeChoice")
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setMinimumWidth(66)
            btn.clicked.connect(lambda _checked=False, m=key: self._vm.set_mode(m))
            self._layout_buttons[key] = btn
            strip.addWidget(btn)
        row.addWidget(group)
        self._theme_button = QPushButton()
        self._theme_button.setObjectName("railUtility")
        row.addWidget(self._theme_button)
        self._run_button = QPushButton("求解")
        self._run_button.setObjectName("focalAction")
        self._cancel_button = QPushButton("取消任务")
        self._cancel_button.setObjectName("quietAction")
        self._restore_button = _button("恢复参数", "quietAction", self._restore_selected_model)
        row.addWidget(self._restore_button)
        row.addWidget(self._run_button)
        row.addWidget(self._cancel_button)
        return header

    def _inspector(self) -> QFrame:
        self._detail = QFrame()
        self._detail.setObjectName("modelInspector")
        self._detail.setFixedWidth(220)
        box = QVBoxLayout(self._detail)
        box.setContentsMargins(16, 17, 16, 17)
        box.setSpacing(9)
        box.addWidget(_label("参数检查器", "panelHeading"))
        self._parameter = _label("", "inspectorSection")
        self._parameter.setWordWrap(True)
        box.addWidget(self._parameter)
        self._properties: list[QLabel] = []
        for name in ("单位", "下界", "上界", "目标系数"):
            row = QHBoxLayout()
            row.addWidget(_label(name, "inspectorKey"))
            row.addStretch()
            value = _label("—", "inspectorValue")
            self._properties.append(value)
            row.addWidget(value)
            box.addLayout(row)
        box.addSpacing(12)
        self._edit_bound = _button("编辑所选变量上界", "quietAction", self._edit_upper)
        box.addWidget(self._edit_bound)
        box.addSpacing(16)
        box.addWidget(_label("此修订的求解值", "inspectorKey"))
        self._solved_value = _label("尚无结果", "inspectorReading")
        box.addWidget(self._solved_value)
        self._open_result = _button("查看运行记录", "quietAction", lambda: self._switch_pane("run"))
        box.addWidget(self._open_result)
        box.addStretch()
        self._detail.hide()
        self._inspector_opacity = QGraphicsOpacityEffect(self._detail)
        self._detail.setGraphicsEffect(self._inspector_opacity)
        self._reveal = QVariantAnimation(self)
        self._reveal.setDuration(160)
        self._reveal.setStartValue(0.3)
        self._reveal.setEndValue(1.0)
        self._reveal.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._reveal.valueChanged.connect(self._inspector_opacity.setOpacity)
        self._inspector_opacity.setOpacity(1)
        return self._detail

    def _load_production(self) -> None:
        self._switch_pane("model")
        self._model_view.set_model_request(production_request())

    def _show_pump(self) -> None:
        self._switch_pane("model")
        panel = cast(WorkspaceModel, self._model_view)
        panel.starts.hide()
        panel._preview.show()
        panel._power_limit.setFocus()

    def _show_thermal(self) -> None:
        self._switch_pane("dynamics")
        self._dynamics.show_demo()

    def _configure(self) -> None:
        self._switch_pane("providers")

    def _choose_model(self, connection: Connection) -> None:
        if connection.address:
            self._providers.activate(connection)
        else:
            self._switch_pane("providers", connection)

    def _use_connection(self, connection: Connection) -> None:
        self._studio.set_connection(connection)
        if hasattr(self, "review"):
            self.review.sync()
        self._ai_view.connection = connection
        model = connection.model or connection.profile.default_model
        self._model_button.setText(
            self._model_button.fontMetrics().elidedText(model, Qt.TextElideMode.ElideRight, 210)
        )
        self._model_button.setToolTip(connection.label + " · " + model + "    切换 AI 模型")
        if self._vm.pane == "providers":
            self._switch_pane(self._return_to)

    def _build_sentence(self, sentence: str) -> None:
        connection = self._ai_view.connection
        if connection is None:
            super()._build_sentence(sentence)
            return
        self._model_view.set_modeling_message(T.MODELING_BUSY)

        def build(stop: Callable[[], bool]) -> ModelProposal:
            draft, snapshot = generate_script(connection, sentence, "", stop)
            if not isinstance(draft.model, Problem):
                raise ValueError("线性表格只支持连续线性规划，其他问题请在模型编辑器生成")
            return ModelProposal(restore_request(draft.model), snapshot)

        self._jobs.start(build, self._accept_proposal)

    def _submit_script(self, model: Model, snapshot: JsonObject) -> None:
        self._studio_job = True
        if self._store is None:
            self._open_default(lambda: self._submit_script(model, snapshot))
            return
        self._current_run_id = new_id("run")
        self._submitted_revision = self.docs.revision_key()
        try:
            self._active_task = self._bridge.submit(
                model,
                store=self._store,
                run_id=self._current_run_id,
                input_snapshot=self.docs.snapshot(snapshot),
            )
        except (ValueError, OSError, RuntimeError) as error:
            self._model_failed(str(error))
            return
        self._task_projects[self._active_task] = self._store
        self._vm.set_status("running", "求解中")
        self._update_chips()

    def _on_busy(self, busy: bool) -> None:
        super()._on_busy(busy)
        busy = self._model_view._busy or self._studio.jobs.is_busy
        if self._studio.jobs.is_busy:
            self._model_view.set_modeling_busy(True)
            self._project_menu.setEnabled(False)
            self._import_view.setEnabled(False)
            self._cancel_button.show()
            self._cancel_button.setEnabled(True)
            self._run_button.setEnabled(False)
        cast(WorkspaceModel, self._model_view).starts.setEnabled(not busy)
        self._studio.set_busy(busy)
        if hasattr(self, "docs"):
            self.docs.picker.setEnabled(not busy)
        self._dynamics.set_busy(busy)
        self._model_button.setEnabled(not busy and self._vm.pane != "providers")
        self._providers.setEnabled(not busy)
        self._pump_action.setEnabled(not busy and self._model_view.model_shape == (0, 0))
        self._thermal_action.setEnabled(not busy and self._dynamics.model is None)
        self._run_button.setVisible(
            self._vm.pane == "model" and self._model_view.model_shape[0] > 0
        )
        self._restore_button.setVisible(
            self._vm.pane == "run" and self._results_view.selected_record is not None
        )
        self._restore_button.setEnabled(
            not self._model_view._busy and self._results_view.selected_record is not None
        )
        self._production_example.setEnabled(
            not self._model_view._busy and self._model_view.model_shape == (0, 0)
        )
        self._edit_bound.setEnabled(
            not self._model_view._busy and self._model_view._var_table.currentIndex().isValid()
        )

    def _edit_upper(self) -> None:
        table = self._model_view._var_table
        current = table.currentIndex()
        if current.isValid():
            cell = current.siblingAtColumn(3)
            table.setCurrentIndex(cell)
            table.setFocus()
            table.edit(cell)

    def _setup_table(self, *, resize: bool = False) -> None:
        panel = self._model_view
        if panel._busy or self.docs.jobs.is_busy:
            return
        original = None
        if panel.model_shape[0]:
            current, error = panel.to_request()
            if current is None:
                self._status_message(error)
                return
            if resize:
                original = current
        setup = TableSetup(self, original)
        try:
            if not setup.exec() or setup.request is None:
                return
            if original is None:
                self.docs.new_linear(setup.request)
            elif original != setup.request:
                panel.resize_request(setup.request)
        finally:
            setup.deleteLater()

    def _connect(self) -> None:
        # Use the same asynchronous submission and persistence paths in both layouts.
        panel = cast(WorkspaceModel, self._model_view)
        panel.blank.clicked.connect(self._setup_table)
        panel.new_table.clicked.connect(self._setup_table)
        panel.resize_table.clicked.connect(lambda: self._setup_table(resize=True))
        panel.production.clicked.connect(self._production_example.trigger)
        panel.pump.clicked.connect(self._pump_action.trigger)
        panel.from_csv.clicked.connect(lambda: self._switch_pane("import"))
        self._results_view.enable_navigation()
        self._ai_view.history.show()
        self._ai_view._send.setToolTip("发送当前消息    Ctrl+Enter")
        self._results_view.explainRequested.connect(self._ask_review)
        self._results_view.buildRequested.connect(lambda: self._switch_pane("studio"))
        self._ai_view.historyRequested.connect(lambda: self._switch_pane("run"))
        self._motion.toggled.connect(self._set_motion)
        self._quiet_charts.toggled.connect(self._set_quiet_charts)
        self._set_motion(self._motion.isChecked())
        self._studio.pages.currentChanged.connect(self._sync_orbit)
        self._theme_button.clicked.connect(self._toggle_theme)
        self._studio.submit.connect(self._submit_script)
        self._studio.builder.simulate.connect(self._debug_model)
        self._studio.configure.connect(self._configure)
        self._picker.manage.connect(self._configure)
        self._picker.chosen.connect(self._choose_model)
        self._providers.activated.connect(self._use_connection)
        self._providers.dismissed.connect(lambda: self.docs.travel(-1))
        self._studio.history.connect(lambda: self._switch_pane("run"))
        self._studio.jobs.busyChanged.connect(self._on_busy)
        self._studio.drawerChanged.connect(
            lambda shown: self._settings.setValue("studio/assistant", shown)
        )
        self._run_button.clicked.connect(self._run)
        self._cancel_button.clicked.connect(self._cancel)
        self._studio.cancelAssistant.connect(self._cancel)
        self._vm.themeChanged.connect(self._on_theme_changed)
        self._vm.modeChanged.connect(self._on_mode_changed)
        self._bridge.busyChanged.connect(self._on_busy)
        self._bridge.resultReady.connect(self._on_result)
        self._bridge.failed.connect(self._on_failed)
        self._bridge.settled.connect(self._on_settled)
        self._model_view.sentenceSubmitted.connect(self._build_sentence)
        self._model_view.modelChanged.connect(self._model_changed)
        self._dynamics.requested.connect(self._simulate)
        self._dynamics.sentenceRequested.connect(self._dynamic_sentence)
        self._dynamics.historyRequested.connect(lambda: self._switch_pane("run"))
        self._dynamics.changed.connect(self._dynamic_status)
        self._jobs.busyChanged.connect(self._on_busy)
        self._jobs.failed.connect(self._model_failed)
        self._results_view.runSelected.connect(self._selected)
        self._ai_view.stopped.connect(self._finish_close)
        run = QAction("运行当前模型", self)
        run.setShortcuts([QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter")])
        run.triggered.connect(self._run_current)
        self.addAction(run)

    def _ask_review(self) -> None:
        if self._store is not None and not isinstance(self._store, ProjectFile):
            self._switch_pane("ai")
        elif not self.review.expanded:
            self.review.toggle()

    def _run_current(self) -> None:
        if self._vm.pane == "studio":
            if self._studio.control_form.isVisible():
                self._studio.control_form.apply.click()
            elif self._studio.sample_form.isVisible():
                self._studio.sample_form.apply.click()
            elif self._studio.prompt.hasFocus():
                self._studio.send.click()
            else:
                self._studio.execute.click()
        elif self._vm.pane == "ai":
            self._ai_view._send.click()
        elif self._vm.pane == "dynamics":
            if self._dynamics.prompt.hasFocus():
                self._dynamics.propose.click()
            else:
                self._dynamics.run.click()
        elif self._model_view._sentence.hasFocus() and self._vm.pane == "model":
            self._model_view.submit_sentence()
        elif self._vm.pane == "model":
            self._run()

    def _dynamic_status(self) -> None:
        if self._vm.pane == "dynamics":
            self._chip_model.setText(self._dynamics.revision.text())

    def closeEvent(self, event: QCloseEvent) -> None:
        def resume_close() -> None:
            self.close()

        if self.docs.jobs.is_busy:
            event.ignore()
            return
        if (self._store is None or isinstance(self._store, ProjectFile)) and not self.docs.keep(
            resume_close
        ):
            event.ignore()
            return
        self.review.cancel()
        self.data_view.jobs.cancel()
        self.data_view.stats.cancel()
        self._studio.jobs.cancel()
        self._studio.plot_jobs.cancel()
        self._providers.leave()
        super().closeEvent(event)

    _empty_project_pane = "studio"

    def _debug_model(self) -> None:
        source = self._studio.editor.toPlainText()
        parent = self._studio.snapshot.get("revision_id")

        def open_model(draft: ScriptModel) -> None:
            if self._vm.pane != "studio" or not isinstance(draft.model, DynamicModel):
                return
            self.docs.muted = True
            self._dynamics.start_model(
                draft.model, {"source": "editor", "parent_revision_id": parent}
            )
            self.docs.muted = False
            self._switch_pane("dynamics")

        self._studio.jobs.start(lambda _: parse_script(source), open_model)

    def _dynamic_sentence(self, sentence: str) -> None:
        if self._jobs.is_busy or self._bridge.is_busy:
            return
        self._dynamic_job = True
        self._dynamics.notify("正在解析问题描述并校验模型…")
        self._vm.set_status("running", "建模中")
        self._update_chips()

        def accept(data: tuple[DynamicModel, JsonObject]) -> None:
            self._dynamics.start_model(*data)
            self._simulate()

        connection = self._studio.connection

        def build(stop: Callable[[], bool]) -> tuple[DynamicModel, JsonObject]:
            draft, snapshot = generate_script(connection, sentence, "", stop)
            if not isinstance(draft.model, DynamicModel):
                raise ValueError("请描述动态系统，其他类型请使用模型搭建")
            return draft.model, snapshot

        self._jobs.start(build, accept)

    def _simulate(self) -> None:
        if self._jobs.is_busy or self._bridge.is_busy:
            return
        self._dynamic_job = True
        view = self._dynamics
        try:
            model = view.current_model()
        except (ValueError, OverflowError) as exc:
            self._model_failed(str(exc))
            return
        if model != view.model:
            view.install(model, view.child("parameters"))
        if self._store is None:
            view.notify("正在打开本地工程…")
            self._open_default(self._simulate)
            return
        self._current_run_id = new_id("run")
        self._submitted_revision = self.docs.revision_key()
        try:
            self._active_task = self._bridge.submit(
                model,
                store=self._store,
                run_id=self._current_run_id,
                input_snapshot=self.docs.snapshot(view.snapshot),
            )
        except (OSError, ValueError, RuntimeError) as exc:
            self._model_failed(str(exc))
            return
        self._task_projects[self._active_task] = self._store
        self._results_view.show_busy()
        view.notify("正在训练并独立评估…" if model.mode == "train" else "正在计算时域响应…")
        self._vm.set_status("running", "运行中")
        self._update_chips()

    def _on_result(self, task_id: str, solution: AnySolution) -> None:
        if isinstance(solution, TimeResponse):
            if self._task_projects.get(task_id) is not self._store or task_id != self._active_task:
                return
            if self._submitted_revision is not None:
                self.docs.share_response(self._submitted_revision, solution)
            elif self._studio_job:
                self._studio.display(solution)
            else:
                self._dynamics.display(solution)
            if not self._studio_job:
                self._results_view.set_solution(self._current_run_id, solution)
            self._studio_job = self._dynamic_job = False
            self._vm.set_status("done", "仿真完成")
            self._update_chips()
            return
        if self._studio_job and self._task_projects.get(task_id) is self._store:
            self._studio_job = False
            self._studio.display(solution)
            self._vm.set_status("done", "运行结束")
            self._update_chips()
            return
        super()._on_result(task_id, solution)

    def _cancel(self) -> None:
        if self._studio.jobs.cancel():
            self._studio.fail("已取消任务")
            return
        super()._cancel()
        if self._studio_job and not self._bridge.is_busy:
            self._studio_job = False
            self._studio.fail("已取消运行")
        if self._dynamic_job:
            self._dynamic_job = False
            self._dynamics.notify("本次任务已取消。修改参数后可重新运行。")
            self._results_view.show_error("本次任务已取消")

    def _restore_selected_model(self) -> None:
        record = self._results_view.selected_record
        if self._jobs.is_busy or self._bridge.is_busy or record is None:
            return
        saved = dict(record.input_snapshot or {})
        if isinstance(self._store, ProjectFile) and self.docs.restore(saved, record.run_id):
            return
        script = saved.get("script")
        if isinstance(script, str):
            self._studio_job = True
            self._switch_pane("studio")
            self._studio.log("正在恢复运行记录…")

            def read(_: Callable[[], bool]) -> tuple[ScriptModel, AnySolution | None]:
                return parse_script(script), decode_solution(
                    record.solution
                ) if record.solution else None

            def restored(result: tuple[ScriptModel, AnySolution | None]) -> None:
                self._studio_job = False
                self._studio.restore(result[0], saved, result[1])

            self._jobs.start(read, restored)
            return
        if record.problem.get("kind") != "dynamic_model":
            super()._restore_selected_model()
            return
        snapshot = dict(record.input_snapshot or {})
        snapshot.setdefault("revision_id", record.run_id)
        self._dynamic_job = True
        self._switch_pane("dynamics")
        self._dynamics.notify("正在恢复运行时的模型和响应…")

        def load(_stop: Callable[[], bool]) -> tuple[DynamicModel, TimeResponse | None]:
            model = decode_model(record.problem)
            response = decode_solution(record.solution) if record.solution else None
            if not isinstance(model, DynamicModel) or (
                response is not None and not isinstance(response, TimeResponse)
            ):
                raise ValueError("记录中的模型与响应不匹配")
            return model, response

        def restore(data: tuple[DynamicModel, TimeResponse | None]) -> None:
            self._dynamic_job = False
            model, response = data
            self._dynamics.clear()
            self._dynamics.start_model(model, snapshot)
            if response:
                self._dynamics.display(response)
            self._vm.set_status("idle", "已载入修订")
            self._update_chips()

        self._jobs.start(load, restore)

    def _run(self) -> None:
        if self._model_view._error.property("state") == "bad":
            self._status_message(self._model_view._error.text())
            return
        super()._run()

    def _model_failed(self, message: str) -> None:
        if self._studio_job:
            self._studio_job = False
            self._studio.fail(message)
            self._vm.set_status("error", "运行失败")
            self._update_chips()
            return
        if self._dynamic_job:
            self._dynamic_job = False
            self._dynamics.notify(message, error=True)
            self._vm.set_status("error", "请检查模型或服务配置")
            self._update_chips()
            return
        self._status_message(message)
        super()._model_failed(message)

    def _set_layout(self, mode: str) -> None:
        self._vm.set_mode("pro" if mode == "pro" else "pub")

    def _on_mode_changed(self, mode: str) -> None:
        key: Mode = "pro" if mode == "pro" else "pub"
        self._layout_buttons[key].setChecked(True)
        self._view_selector.select(self._layout_buttons[key])
        self._dynamics.set_expert(key == "pro")
        self._studio.set_expert(key == "pro")
        self._sync_inspector()
        self._settings.setValue("mode", key)
        self._refresh_inspector()

    def _sync_inspector(self) -> None:
        show = (
            self._vm.mode == "pro"
            and self._vm.pane == "model"
            and self._model_view.model_shape[0] > 0
        )
        reveal = show and self._detail.isHidden() and self.isVisible()
        self._detail.setVisible(show)
        if reveal and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
            self._reveal.start()

    def _model_changed(self) -> None:
        super()._model_changed()
        if self._vm.pane == "studio":
            self._chip_model.clear()
        cast(WorkspaceModel, self._model_view).refresh_draft_plot()
        self._sync_inspector()
        variables, constraints = self._model_view.model_shape
        if self._vm.pane == "model":
            self._chip_model.setText(f"变量 {variables}    约束 {constraints}    ")
        if self._model_view._dirty:
            self.statusBar().clearMessage()
            invalid = self._model_view._error.property("state") == "bad"
            self._chip_status.setText("参数需修正" if invalid else "改动待求解")
        selection = self._model_view._var_table.selectionModel()
        if selection is not None and selection is not self._observed_selection:
            self._observed_selection = selection
            selection.currentChanged.connect(self._refresh_inspector)
        self._refresh_inspector()

    def _refresh_inspector(self) -> None:
        table = self._model_view._var_table
        model, current = table.model(), table.currentIndex()
        self._edit_bound.setEnabled(current.isValid() and not self._model_view._busy)
        self._solved_value.setText("尚无结果")
        self._open_result.hide()
        if model is None or not current.isValid():
            self._parameter.setText("尚未选择变量")
            for value in self._properties:
                value.setText("—")
            return
        fields = [model.index(current.row(), col).data() for col in range(5)]
        self._parameter.setText(str(fields[0]))
        for value, field in zip(self._properties, fields[1:], strict=True):
            value.setText(str(field) if field not in (None, "") else "—")
        record = self._results_view.selected_record
        plot = cast(WorkspaceModel, self._model_view)._draft_plot
        plot.last_flow = None
        plot.update()
        if (
            record
            and record.input_snapshot
            and record.solution
            and record.input_snapshot.get("revision_id") == self._model_view.revision_id
        ):
            values = record.solution.get("values")
            if isinstance(values, dict) and str(fields[0]) in values:
                self._solved_value.setText(f"{values[str(fields[0])]}  {fields[1] or ''}")
                self._open_result.show()
                a, b = values.get("A泵"), values.get("B泵")
                if isinstance(a, float | int) and isinstance(b, float | int):
                    plot.last_flow = float(a), float(b)

    def _selected(self, run_id: str) -> None:
        super()._selected(run_id)
        if run_id and hasattr(self, "docs") and self._vm.pane == "run":
            self.docs.record()
        if run_id and hasattr(self, "docs"):
            self.docs.highlight_run(run_id)
        if hasattr(self, "review"):
            self.review.sync()
        self._restore_button.setVisible(self._vm.pane == "run" and bool(run_id))
        self._restore_button.setEnabled(
            bool(run_id) and not self._jobs.is_busy and not self._bridge.is_busy
        )
        self._refresh_inspector()

    def _set_motion(self, enabled: bool) -> None:
        self._settings.setValue("view/orbit", enabled)
        if not enabled:
            self._finish_shrink()
        self._refresh_motion()
        self._studio.blank.art.animate(enabled)

    def _set_quiet_charts(self, enabled: bool) -> None:
        self._settings.setValue("view/quietCharts", enabled)
        self._refresh_motion()

    def _refresh_motion(self) -> None:
        pause = self._quiet_charts.isChecked() and self._vm.pane in ("run", "dynamics", "model")
        self._mark.animate(self._motion.isChecked() and not pause)
        if hasattr(self, "review"):
            self.review.signal.orbit.animate(self._motion.isChecked() and not pause)

    def _sync_orbit(self) -> None:
        home = (
            self._vm.pane == "studio" and self._studio.pages.currentWidget() is self._studio.blank
        )
        if home:
            self._finish_shrink()
            self._dock.hide()
        elif self._dock.isHidden():
            self._dock.show()
            if (
                self.isVisible()
                and self._motion.isChecked()
                and self.style().styleHint(QStyle.StyleHint.SH_Widget_Animate)
            ):
                art = self._studio.blank.art
                origin = QRect(art.mapTo(self, QPoint()), art.size())
                destination = QRect(self._dock.mapTo(self, QPoint()), self._dock.size())
                self._mark.setParent(self)
                self._mark.setGeometry(origin)
                self._mark.show()
                self._mark.raise_()
                self._shrink.setStartValue(origin)
                self._shrink.setEndValue(destination)
                self._shrink.start()

    def _finish_shrink(self) -> None:
        self._shrink.stop()
        if self._mark.parentWidget() is not self._dock:
            self._mark.setParent(self._dock)
            self._mark.setGeometry(self._dock.rect())
            self._mark.show()

    def _switch_pane(self, name: str, requested: Connection | None = None) -> None:
        if self._vm.pane != name:
            if self._vm.pane == "providers":
                self._providers.leave()
            if name == "providers":
                self._return_to = self._vm.pane
                self._providers.refresh(requested)
        if hasattr(self, "docs"):
            self.docs.apply_page(name)
        super()._switch_pane(name)
        self._pane_title.setText(_PANES[name])
        self._sky.index = self._pane_index[name]
        self._sky.update()
        self._refresh_motion()
        self._sync_orbit()
        self._chip_model.clear()
        if name == "model":
            n, m = self._model_view.model_shape
            self._chip_model.setText(f"变量 {n}    约束 {m}")
        self._dynamic_status()
        self._on_busy(False)
        self._sync_inspector()
        if hasattr(self, "docs"):
            self.docs.record()
            if name == "import":
                self.data_view.refresh()
            if name == "compare":
                self.compare.refresh()
        if hasattr(self, "review"):
            self.review.sync()

    def _snapshot(self, raw: JsonObject) -> JsonObject:
        return self.docs.snapshot(raw)

    def _choose_project(self, *, create: bool) -> None:
        self.docs.choose(create)

    def _open_default(self, resume: Callable[[], None]) -> None:
        self.docs.default(resume)

    def _on_settled(self, task_id: str, run_id: str, state: str, error: str) -> None:
        super()._on_settled(task_id, run_id, state, error)
        self.docs.reload_history()

    def _use_project(
        self, store: ProjectStore, name: str, run_count: int, *, clear_editor: bool = True
    ) -> None:
        self._results_view.use_run_tree(isinstance(store, ProjectFile))
        super()._use_project(store, name, run_count, clear_editor=clear_editor)
        if clear_editor:
            self._dynamics.clear()
            self._studio.reset()
            self.data_view.reset()
        self._project_name = name
        if hasattr(self, "review"):
            self.review.sync()
        self._project_menu.setTitle("工程")
        self.setWindowTitle(f"{name} · MathAgent")
        self._project_label.setToolTip(name)
        self._project_label.setText(
            self._project_label.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 360)
        )

    def _restore_and_maybe_gate(self) -> None:
        saved = str(self._settings.value("mode", "pro"))
        shown = self._settings.value("studio/assistant", True, type=bool)
        self._set_layout(saved)
        self._on_mode_changed(self._vm.mode)
        self._studio.show_drawer(bool(shown))
        self._use_connection(saved_connection(self._settings))
        if self._settings.value("theme", "dark") == "dark":
            self._vm.set_theme("dark")
        last = str(self._settings.value("project/path", ""))
        if self._store is None and last.lower().endswith(".mathagent"):
            self.docs.open(Path(last))
        self._studio.new.setFocus()

    def _apply_theme(self, theme: Theme) -> None:
        super()._apply_theme(theme)
        self._theme_button.setText("")
        label = "切换至浅色" if theme == "dark" else "切换至深色"
        self._theme_button.setToolTip(label)
        self._theme_button.setAccessibleName(label)
        palette = tokens_for(theme)
        self._studio.set_theme(theme)
        self._dynamics.set_theme(theme)
        self._results_view._response_chart.set_theme(theme)
        self.compare.chart.set_theme(theme)
        self._results_view.chart.set_theme_colors(
            palette["ws_accent"],
            palette["ws_trace"],
            palette["ws_ink"],
            palette["ws_muted"],
            palette["ws_line"],
        )
        self._mark.colors = palette
        self._mark.update()
        for key, glyph in zip(
            _PANES,
            (
                "\ue943",
                "\ue9d9",
                "\ue80a",
                "\ue8b5",
                "\ue8f1",
                "\ue81c",
                "\ue9d2",
                "\ue8fd",
                "\ue713",
                "\ue946",
                "\ue897",
            ),
            strict=True,
        ):
            icon = _rail_icon(glyph, palette["ws_rail_fg"])
            icon.addPixmap(
                _rail_icon(glyph, palette["ws_accent"]).pixmap(36, 36),
                QIcon.Mode.Normal,
                QIcon.State.On,
            )
            self._tabs[key].setIcon(icon)
            self._tabs[key].setIconSize(QSize(18, 18))
        self._theme_button.setIcon(_rail_icon("\ue706", palette["ws_rail_fg"]))
        self._model_button.setIcon(_model_icon(palette))
        if hasattr(self, "review"):
            self.review.model.setIcon(self._model_button.icon())
            self.review.signal.orbit.colors = palette
            self.review.signal.orbit.update()
        for action, glyph in (
            (self._studio.open_file, "\ue8e5"),
            (self._studio.save_file, "\ue74e"),
            (self._studio.new, "\ue710"),
            (self._studio.toggle, "\ue8f2"),
            (self._studio.validate, "\ue73e"),
        ):
            action.setIcon(_rail_icon(glyph, palette["ws_rail_fg"]))
        self._studio.execute.setIcon(_rail_icon("\ue768", palette["ws_on_accent"]))
        plot = cast(WorkspaceModel, self._model_view)._plot
        sketch = cast(WorkspaceModel, self._model_view)._schematic
        sketch.colors = palette
        sketch.update()
        plot.colors = palette
        plot.update()
        draft = cast(WorkspaceModel, self._model_view)._draft_plot
        draft.colors = palette
        draft.update()
