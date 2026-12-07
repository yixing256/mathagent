"""模型定义视图（分工说明书 B1）。

可改目标方向、机时、变量上下界与目标系数、约束系数；
就地校验非法输入并生成 SolveRequest 交给 services。
❌ 本视图不 import mathagent.solvers（00-base.md §5 依赖方向）。
"""

from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import hint_row, make_card, section_title, set_property
from mathagent.core.lp_types import Constraint, Variable
from mathagent.services.solve_service import Direction, SolveRequest

VAR_HEADERS: tuple[str, ...] = ("ID", "单位", "下界", "上界", "目标系数")
CON_HEADERS: tuple[str, ...] = ("约束", "关系", "甲系数", "乙系数")


def _cell(table: QTableWidget, row: int, col: int) -> str:
    item = table.item(row, col)
    return item.text().strip() if item is not None else ""


def _finite(raw: str) -> bool:
    try:
        return math.isfinite(float(raw))
    except ValueError:
        return False


class ModelView(QWidget):
    """首版聚焦 C2 排产基线：两变量、一条机时 ≤ 约束。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.MODEL_TITLE, T.MODEL_HINT)

        self._direction = QComboBox()
        self._direction.addItem(T.MODEL_MAX)
        self._direction.addItem(T.MODEL_MIN)
        layout.addWidget(hint_row(T.MODEL_OBJECTIVE, self._direction))

        self._machine = QDoubleSpinBox()
        self._machine.setRange(0.0, 1_000_000.0)
        self._machine.setDecimals(2)
        self._machine.setValue(4.0)
        layout.addWidget(hint_row(T.MODEL_MACHINE_HOURS, self._machine))

        layout.addWidget(section_title(T.MODEL_VARS))
        self._var_table = QTableWidget(2, len(VAR_HEADERS))
        self._setup_table(self._var_table, VAR_HEADERS)
        layout.addWidget(self._var_table)

        layout.addWidget(section_title(T.MODEL_CONS))
        self._con_table = QTableWidget(1, len(CON_HEADERS))
        self._setup_table(self._con_table, CON_HEADERS)
        layout.addWidget(self._con_table)

        self._error = QLabel(T.MODEL_VALID)
        self._error.setObjectName("hint")
        self._error.setWordWrap(True)
        layout.addWidget(self._error)
        root.addWidget(card)
        root.addStretch(1)

        self._fill_defaults()
        self._var_table.cellChanged.connect(lambda *_: self.validate())
        self._con_table.cellChanged.connect(lambda *_: self.validate())
        self._machine.valueChanged.connect(lambda *_: self.validate())
        self.validate()

    @staticmethod
    def _setup_table(table: QTableWidget, headers: tuple[str, ...]) -> None:
        table.setHorizontalHeaderLabels(list(headers))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setMinimumHeight(88)

    def _put(self, table: QTableWidget, row: int, col: int, value: str, editable: bool = True) -> None:
        item = QTableWidgetItem(value)
        if not editable:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        table.setItem(row, col, item)

    def _fill_defaults(self) -> None:
        for row, values in enumerate(
            (("甲", "批", "0", "2", "3"), ("乙", "批", "0", "3", "2"))
        ):
            for col, value in enumerate(values):
                self._put(self._var_table, row, col, value, editable=col > 0)
        for col, value in enumerate(("机时", "<=", "1", "1")):
            self._put(self._con_table, 0, col, value, editable=col in (0, 2, 3))

    def validate(self) -> bool:
        """三态之「异常态」：非法数值就地标红并给出行列定位。"""
        numeric_var_cols = (2, 3, 4)
        con_cols = (2, 3)
        problems: list[str] = []
        for row in range(self._var_table.rowCount()):
            for col in numeric_var_cols:
                raw = _cell(self._var_table, row, col)
                if raw and not _finite(raw):
                    problems.append(
                        T.MODEL_ERR_NONNUMERIC.format(row=row + 1, field=VAR_HEADERS[col])
                    )
        for col in con_cols:
            raw = _cell(self._con_table, 0, col)
            if raw and not _finite(raw):
                problems.append(T.MODEL_ERR_NONNUMERIC.format(row=1, field=CON_HEADERS[col]))

        bad = bool(problems)
        set_property(self._var_table, "invalid", "true" if bad else "false")
        set_property(self._con_table, "invalid", "true" if any(problems) else "false")
        self._error.setText((T.MODEL_INVALID + "；".join(problems)) if bad else T.MODEL_VALID)
        set_property(self._error, "state", "bad" if bad else "ok")
        return not bad

    def to_request(self) -> tuple[SolveRequest | None, str]:
        """从表格构造不可变输入快照；失败返回可读原因，绝不静默填 0。"""
        if not self.validate():
            return None, self._error.text()
        try:
            variables: list[Variable] = []
            objective: list[float] = []
            for row in range(self._var_table.rowCount()):
                var_id = _cell(self._var_table, row, 0) or f"x{row + 1}"
                unit = _cell(self._var_table, row, 1)
                lower_raw = _cell(self._var_table, row, 2)
                upper_raw = _cell(self._var_table, row, 3)
                coef_raw = _cell(self._var_table, row, 4)
                variables.append(
                    Variable(
                        var_id,
                        unit,
                        float(lower_raw) if lower_raw else 0.0,
                        float(upper_raw) if upper_raw else None,
                    )
                )
                objective.append(float(coef_raw) if coef_raw else 0.0)
            coeffs = tuple(
                float(_cell(self._con_table, 0, col) or 0.0) for col in (2, 3)
            )
            name = _cell(self._con_table, 0, 0) or "机时"
            direction: Direction = "max" if self._direction.currentIndex() == 0 else "min"
            request = SolveRequest(
                variables=tuple(variables),
                objective=tuple(objective),
                matrix=(coeffs,),
                constraints=(Constraint(name, "<=", "机时"),),
                rhs=(self._machine.value(),),
                direction=direction,
                objective_unit="万元",
            )
            return request, ""
        except ValueError as exc:
            return None, T.MODEL_INVALID + str(exc)
