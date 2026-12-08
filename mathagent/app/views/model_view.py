"""按产品 ID 展示排产 LP。表格仅为可见单元格生成文本。"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    Qt,
)
from PySide6.QtWidgets import (
    QComboBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import hint_row, make_card, section_title, set_property
from mathagent.core.contracts import Problem as NamedProblem
from mathagent.core.lp_types import Problem
from mathagent.services.solve_service import SolveRequest, production_request

_ROOT_INDEX = QModelIndex()


def _number(text: str, row: int, field: str) -> float:
    try:
        value = float(text)
        if math.isfinite(value):
            return value
    except ValueError:
        pass
    message = T.MODEL_ERR_NONNUMERIC if text else T.MODEL_MISSING
    raise ValueError(message.format(row=row + 1, field=field))


class _ModelTable(QAbstractTableModel):
    """只保存改过的单元格；原值直接来自所选模型快照。"""

    def __init__(self, request: SolveRequest, capacity: int, *, variable_table: bool) -> None:
        super().__init__()
        self.request = request
        self.capacity = capacity
        self.variables = variable_table
        self.edits: dict[tuple[int, int], str] = {}
        self.numbers: dict[tuple[int, int], float | None] = {}
        self.errors: dict[tuple[int, int], str] = {}

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT_INDEX) -> int:
        if parent.isValid():
            return 0
        return len(self.request.variables if self.variables else self.request.constraints)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT_INDEX) -> int:
        if parent.isValid():
            return 0
        return len(T.MODEL_VAR_HEADERS) if self.variables else 3 + len(self.request.variables)

    def _header(self, col: int) -> str:
        if self.variables:
            return T.MODEL_VAR_HEADERS[col]
        if col < 2:
            return T.MODEL_CON_HEADERS[col]
        if col == self.columnCount() - 1:
            return T.MODEL_LIMIT
        return T.MODEL_COEFFICIENT.format(name=self.request.variables[col - 2].id)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._header(section)
        return super().headerData(section, orientation, role)

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        flags = super().flags(index)
        if (
            index.isValid()
            and index.column() >= 2
            and (
                self.variables
                or (index.row(), index.column()) != (self.capacity, self.columnCount() - 1)
            )
        ):
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if not index.isValid() or role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.EditRole,
        ):
            return None
        row, col = index.row(), index.column()
        if (row, col) in self.edits:
            return self.edits[row, col]
        if self.variables:
            var = self.request.variables[row]
            value = (var.id, var.unit, var.lower, var.upper, self.request.objective[row])[col]
        elif col < 2:
            con = self.request.constraints[row]
            value = (con.id, con.sense)[col]
        elif col == self.columnCount() - 1:
            value = T.MODEL_SEE_MACHINE if row == self.capacity else self.request.rhs[row]
        else:
            value = self.request.matrix[row][col - 2]
        return "" if value is None else str(value)

    def setData(
        self,
        index: QModelIndex | QPersistentModelIndex,
        value: object,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if role != Qt.ItemDataRole.EditRole or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        row, col = index.row(), index.column()
        text = str(value).strip()
        self.edits[row, col] = text
        try:
            self.numbers[row, col] = (
                None
                if self.variables and col in (2, 3) and not text
                else _number(text, row, self._header(col))
            )
            self.errors.pop((row, col), None)
        except ValueError as exc:
            self.errors[row, col] = str(exc)
        self.dataChanged.emit(index, index)
        return True


class ModelView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.MODEL_TITLE, T.MODEL_HINT)
        self._direction = QComboBox()
        self._direction.addItems([T.MODEL_MAX, T.MODEL_MIN])
        layout.addWidget(hint_row(T.MODEL_OBJECTIVE, self._direction))
        self._machine, self._constant = QLineEdit(), QLineEdit()
        layout.addWidget(hint_row(T.MODEL_MACHINE_HOURS, self._machine))
        layout.addWidget(hint_row(T.MODEL_CONST, self._constant))
        self._var_table, self._con_table = QTableView(), QTableView()
        for table, title in ((self._var_table, T.MODEL_VARS), (self._con_table, T.MODEL_CONS)):
            layout.addWidget(section_title(title))
            table.verticalHeader().setVisible(False)
            table.setMinimumHeight(88)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            layout.addWidget(table)
        self._error = QLabel()
        self._error.setObjectName("hint")
        self._error.setWordWrap(True)
        layout.addWidget(self._error)
        root.addWidget(card)
        root.addStretch(1)
        self._show_request(production_request(), 0)
        self._machine.textChanged.connect(self.validate)
        self._constant.textChanged.connect(self.validate)

    def _show_request(self, request: SolveRequest, capacity: int) -> None:
        self._baseline, self._capacity = request, capacity
        # Keep both old Qt models alive until the views point at their replacements.
        variables = _ModelTable(request, capacity, variable_table=True)
        limits = _ModelTable(request, capacity, variable_table=False)
        self._var_table.setModel(variables)
        self._con_table.setModel(limits)
        self._variables, self._limits = variables, limits
        self._direction.setCurrentIndex(0 if request.direction == "max" else 1)
        with QSignalBlocker(self._machine), QSignalBlocker(self._constant):
            self._machine.setText(str(request.rhs[capacity]))
            self._constant.setText(str(request.constant))
        variables.dataChanged.connect(self.validate)
        limits.dataChanged.connect(self.validate)
        self.validate()

    def set_imported_model(self, model: NamedProblem) -> None:
        self.set_saved_model(model.to_linear_problem())

    def set_saved_model(self, problem: object) -> bool:
        """有一个机时行的排产 LP 可重开，包括 A 以额外约束记录的产品上限。"""
        if not isinstance(problem, Problem):
            return False
        capacity = [i for i, row in enumerate(problem.constraints) if row.unit in {"小时", "机时"}]
        if len(capacity) != 1 or not problem.variables:
            return False
        objective, rhs = np.asarray(problem.objective), np.asarray(problem.rhs)
        matrix = np.asarray(
            problem.matrix.toarray() if hasattr(problem.matrix, "toarray") else problem.matrix
        )
        n, m = len(problem.variables), len(problem.constraints)
        if objective.shape != (n,) or rhs.shape != (m,) or matrix.shape != (m, n):
            return False
        self._show_request(
            SolveRequest(
                problem.variables,
                tuple(objective),
                tuple(map(tuple, matrix)),
                problem.constraints,
                tuple(rhs),
                problem.direction,
                problem.constant,
                problem.objective_unit,
            ),
            capacity[0],
        )
        return True

    def validate(self) -> bool:
        errors = self._variables.errors or self._limits.errors
        error = next(iter(errors.values()), "")
        if not error:
            try:
                _number(self._machine.text(), self._capacity, T.MODEL_MACHINE_HOURS)
                _number(self._constant.text(), 0, T.MODEL_CONST)
            except ValueError as exc:
                error = str(exc)
        self._error.setText(T.MODEL_INVALID + error if error else T.MODEL_VALID)
        set_property(self._error, "state", "bad" if error else "ok")
        for table in (self._var_table, self._con_table):
            set_property(table, "invalid", "true" if error else "false")
        return not error

    def to_request(self) -> tuple[SolveRequest | None, str]:
        if not self.validate():
            return None, self._error.text()
        base = self._baseline
        variables, objective = base.variables, base.objective
        if self._variables.numbers:
            vs, obj = list(variables), list(objective)
            for (row, col), value in self._variables.numbers.items():
                if col == 2:
                    vs[row] = replace(vs[row], lower=value)
                elif col == 3:
                    vs[row] = replace(vs[row], upper=value)
                elif value is not None:
                    obj[row] = value
            variables, objective = tuple(vs), tuple(obj)
        rhs = list(base.rhs)
        rhs[self._capacity] = float(self._machine.text())
        changed_rows: dict[int, list[float]] = {}
        for (row, col), value in self._limits.numbers.items():
            if value is None:
                continue
            if col == len(variables) + 2:
                rhs[row] = value
            else:
                if row not in changed_rows:
                    changed_rows[row] = list(base.matrix[row])
                changed_rows[row][col - 2] = value
        matrix = list(base.matrix)
        for row, coefficients in changed_rows.items():
            matrix[row] = tuple(coefficients)
        return replace(
            base,
            variables=variables,
            objective=objective,
            matrix=tuple(matrix),
            rhs=tuple(rhs),
            direction="max" if self._direction.currentIndex() == 0 else "min",
            constant=float(self._constant.text()),
        ), ""
