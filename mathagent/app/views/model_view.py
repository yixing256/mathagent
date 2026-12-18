"""从问题描述建立连续线性模型，并编辑变量、目标与约束。"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Literal

from PySide6.QtCore import (
    QAbstractItemModel,
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    Qt,
    Signal,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import hint_row, section_title, set_property
from mathagent.services.documents import linear_source, resize_linear
from mathagent.services.modeling import MODEL_SCOPE, restore_request
from mathagent.services.solve_service import SolveRequest, production_request

_ROOT_INDEX = QModelIndex()
_SENSES: dict[str, Literal["<=", ">=", "="]] = {
    "<=": "<=",
    ">=": ">=",
    "=": "=",
    "≤": "<=",
    "≥": ">=",
}


def _number(text: str, row: int, field: str) -> float:
    try:
        value = float(text)
        if math.isfinite(value):
            return value
    except ValueError:
        pass
    message = T.MODEL_ERR_NONNUMERIC if text else T.MODEL_MISSING
    raise ValueError(message.format(row=row + 1, field=field))


class TableSetup(QDialog):
    """Create a separate draft or resize the current one with explicit data loss consent."""

    def __init__(self, parent: QWidget, original: SolveRequest | None = None) -> None:
        super().__init__(parent)
        self.original = original
        self.setObjectName("linearSetup")
        self.request: SolveRequest | None = None
        self.setWindowTitle("调整表格规模" if original else "新建空白表格")
        self.setMinimumWidth(466)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        layout.addWidget(section_title("连续线性规划"))
        fields = QHBoxLayout()
        self.columns, self.rows = QSpinBox(), QSpinBox()
        for label, field, count in (
            ("变量数", self.columns, len(original.variables) if original else 2),
            ("约束数", self.rows, len(original.constraints) if original else 2),
        ):
            field.setRange(1, 1000)
            field.setValue(count)
            field.setAccessibleName(label)
            field.setMinimumHeight(32)
            field.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            field.setAlignment(Qt.AlignmentFlag.AlignCenter)
            field.setMinimumWidth(66)
            caption = QLabel(label)
            caption.setObjectName("hint")
            caption.setBuddy(field)
            fields.addWidget(caption)
            for text, action, step in (("−", "减少", field.stepDown), ("+", "增加", field.stepUp)):
                button = QPushButton(text)
                button.setFixedSize(32, 32)
                button.setAccessibleName(action + label)
                button.setAutoDefault(False)
                button.setAutoRepeat(True)
                button.clicked.connect(step)
                fields.addWidget(button)
                if text == "−":
                    fields.addWidget(field, 1)
            if field is self.columns:
                fields.addSpacing(12)
        layout.addLayout(fields)
        self.unit = QLineEdit(original.objective_unit if original else "")
        self.unit.setMaxLength(64)
        self.unit.setPlaceholderText("可选，例如 元、吨、小时")
        layout.addWidget(hint_row("目标单位", self.unit))
        self.hint = QLabel()
        self.hint.setObjectName("sheetHint")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("取消")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.apply_button = QPushButton()
        self.apply_button.setDefault(True)
        self.apply_button.setObjectName("focalAction")
        self.apply_button.clicked.connect(self._submit)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)
        self.columns.valueChanged.connect(self._describe)
        self.rows.valueChanged.connect(self._describe)
        self._describe()
        self.columns.selectAll()

    def _describe(self) -> None:
        n, m = self.columns.value(), self.rows.value()
        old = self.original
        removed = []
        if old and n < len(old.variables):
            removed.append(f"最后 {len(old.variables) - n} 个变量及对应系数列")
        if old and m < len(old.constraints):
            removed.append(f"最后 {len(old.constraints) - m} 条约束")
        if removed:
            self.apply_button.setDefault(False)
            self.apply_button.setAutoDefault(False)
            self.hint.setText("缩小后将删除" + "和".join(removed) + "。请确认这些数据不再需要。")
            self.apply_button.setText("确认删除并调整")
        elif old:
            self.apply_button.setDefault(True)
            self.hint.setText("保留已有数据。新增变量下界为 0，上界不限，新增系数均为 0。")
            self.apply_button.setText("应用调整")
        else:
            self.hint.setText("创建独立草稿，保留已有模型。默认最大化，变量非负，系数均为 0。")
            self.apply_button.setText("创建表格")

    def _submit(self) -> None:
        n, m = self.columns.value(), self.rows.value()
        if n * m <= 100000:
            request = resize_linear(n, m, self.original)
            if len(linear_source(request)) <= 500000:
                self.request = replace(request, objective_unit=self.unit.text().strip())
                self.accept()
                return
        self.hint.setText("表格超过模型的 50 万字符上限，请减少变量或约束数量。")


class _RelationEditor(QStyledItemDelegate):
    def createEditor(
        self,
        parent: QWidget,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> QWidget:
        editor = QComboBox(parent)
        editor.addItems(["≤", "=", "≥"])
        editor.activated.connect(lambda: self.commitData.emit(editor))
        editor.activated.connect(lambda: self.closeEditor.emit(editor))
        return editor

    def setEditorData(self, editor: QWidget, index: QModelIndex | QPersistentModelIndex) -> None:
        if isinstance(editor, QComboBox):
            value = str(index.data(Qt.ItemDataRole.EditRole))
            editor.setCurrentText({"<=": "≤", ">=": "≥"}.get(value, value))

    def setModelData(
        self, editor: QWidget, model: QAbstractItemModel, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText())


class _ModelTable(QAbstractTableModel):
    """只保存改过的单元格；原值直接来自所选模型快照。"""

    def __init__(self, request: SolveRequest, capacity: int, *, variable_table: bool) -> None:
        super().__init__()
        self.request = request
        self.capacity = capacity
        self.variables = variable_table
        self.variable_names: dict[tuple[int, int], str] = {}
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
        name = self.variable_names.get((col - 2, 0), self.request.variables[col - 2].id)
        return T.MODEL_COEFFICIENT.format(name=name)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._header(section)
        return super().headerData(section, orientation, role)

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.isValid() and (
            self.variables
            or (index.row(), index.column()) != (self.capacity, self.columnCount() - 1)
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
            value = (con.id, {"<=": "≤", ">=": "≥"}.get(con.sense, con.sense))[col]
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
        if not self.variables and col == 1:
            text = {"<=": "≤", ">=": "≥"}.get(text, text)
        self.edits[row, col] = text
        try:
            if col == 0 or (self.variables and col == 1):
                if (not text and col == 0) or len(text) > 64 or not text.isprintable():
                    field = self._header(col)
                    raise ValueError(f"第 {row + 1} 行的{field}需使用有效文字，最多 64 个字符。")
            elif not self.variables and col == 1:
                if text not in _SENSES:
                    raise ValueError(T.MODEL_CON_RELATION.format(row=row + 1))
            else:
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
    sentenceSubmitted = Signal(str)
    modelChanged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._baseline: SolveRequest | None = None
        self._busy = False
        self._dirty = False
        self._revision_id = ""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        prompt = QFrame()
        prompt.setObjectName("card")
        prompt_layout = QVBoxLayout(prompt)
        prompt_layout.setContentsMargins(16, 12, 16, 12)
        title = QLabel(T.MODEL_SENTENCE_TITLE)
        title.setObjectName("cardTitle")
        prompt_layout.addWidget(title)
        self._sentence = QPlainTextEdit()
        self._sentence.setObjectName("sentenceInput")
        self._sentence.setAccessibleName(T.MODEL_SENTENCE_LABEL)
        self._sentence.setPlaceholderText(T.MODEL_SENTENCE_HINT)
        self._sentence.setFixedHeight(72)
        title.setBuddy(self._sentence)
        prompt_layout.addWidget(self._sentence)
        actions = QHBoxLayout()
        self._generate = QPushButton(T.MODEL_SENTENCE_RUN)
        self._generate.setObjectName("buildModelButton")
        self._example = QPushButton(T.MODEL_EXAMPLE)
        self._example.setObjectName("loadExampleButton")
        actions.addWidget(self._generate)
        actions.addWidget(self._example)
        actions.addStretch()
        prompt_layout.addLayout(actions)
        boundary = QLabel(MODEL_SCOPE)
        boundary.setObjectName("hint")
        boundary.setWordWrap(True)
        prompt_layout.addWidget(boundary)
        self._feedback = QLabel()
        self._feedback.setObjectName("modelingMessage")
        self._feedback.setWordWrap(True)
        self._feedback.setTextFormat(Qt.TextFormat.PlainText)
        prompt_layout.addWidget(self._feedback)
        root.addWidget(prompt)
        self._generate.clicked.connect(self.submit_sentence)
        self._example.clicked.connect(lambda: self.set_model_request(production_request()))
        self._sentence.textChanged.connect(self._update_actions)

        self._editor = QFrame()
        self._editor.setObjectName("card")
        layout = QVBoxLayout(self._editor)
        layout.setContentsMargins(16, 12, 16, 12)
        header = QHBoxLayout()
        self._editor_header = header
        heading = QLabel(T.MODEL_EDITOR)
        heading.setObjectName("cardTitle")
        header.addWidget(heading)
        header.addStretch()
        self._revision = QLabel()
        self._revision.setObjectName("hint")
        self._revision.setTextFormat(Qt.TextFormat.PlainText)
        self._revision.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        header.addWidget(self._revision)
        layout.addLayout(header)
        self._direction = QComboBox()
        self._direction.addItems([T.MODEL_MAX, T.MODEL_MIN])
        settings = QHBoxLayout()
        settings.addWidget(hint_row(T.MODEL_OBJECTIVE, self._direction))
        self._machine, self._constant = QLineEdit(), QLineEdit()
        self._machine_row = hint_row(T.MODEL_MACHINE_HOURS, self._machine)
        settings.addWidget(self._machine_row)
        settings.addWidget(hint_row(T.MODEL_CONST, self._constant))
        layout.addLayout(settings)
        self._var_table, self._con_table = QTableView(), QTableView()
        self._con_table.setItemDelegateForColumn(1, _RelationEditor(self._con_table))
        for table, label in ((self._var_table, T.MODEL_VARS), (self._con_table, T.MODEL_CONS)):
            layout.addWidget(section_title(label))
            table.verticalHeader().setVisible(False)
            table.setMinimumHeight(88)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            layout.addWidget(table)
        self._error = QLabel()
        self._error.setObjectName("hint")
        self._error.setWordWrap(True)
        self._error.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._error)
        root.addWidget(self._editor)
        root.addStretch(1)
        self.clear_model()
        self._machine.textChanged.connect(self._changed)
        self._constant.textChanged.connect(self._changed)
        self._direction.currentIndexChanged.connect(self._changed)

    @property
    def revision_id(self) -> str:
        return self._revision_id

    @property
    def model_shape(self) -> tuple[int, int]:
        if self._baseline is None:
            return 0, 0
        return len(self._baseline.variables), len(self._baseline.constraints)

    def set_revision_id(self, revision_id: str) -> None:
        self._revision_id = revision_id
        self._dirty = False
        self._update_revision()

    def _update_revision(self) -> None:
        text = (
            T.MODEL_REVISION.format(revision=self._revision_id)
            if self._revision_id
            else T.MODEL_DRAFT
        )
        self._revision.setText(T.MODEL_EDITED.format(revision=text) if self._dirty else text)

    def clear_model(self) -> None:
        self._baseline = None
        self.set_revision_id("")
        self._var_table.setModel(None)
        self._con_table.setModel(None)
        self._sentence.clear()
        self._editor.hide()
        self._example.show()
        self.set_modeling_message(T.MODEL_EMPTY)
        self._update_actions()
        self.modelChanged.emit()

    def _update_actions(self) -> None:
        self._generate.setEnabled(not self._busy and bool(self._sentence.toPlainText().strip()))
        self._example.setEnabled(not self._busy)

    def submit_sentence(self) -> None:
        sentence = self._sentence.toPlainText().strip()
        if self._busy or not sentence:
            return
        if self._dirty:
            confirm = QMessageBox.question(
                self,
                T.MODEL_REPLACE_TITLE,
                T.MODEL_REPLACE_MESSAGE,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
        self.sentenceSubmitted.emit(sentence)

    def set_modeling_message(self, text: str) -> None:
        self._feedback.setText(text)
        self._feedback.setVisible(bool(text))

    def set_modeling_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sentence.setReadOnly(busy)
        self._editor.setEnabled(not busy)
        self._update_actions()

    def _changed(self) -> None:
        self._dirty = True
        self.validate()
        self._update_revision()
        self.modelChanged.emit()

    def set_model_request(self, request: SolveRequest, revision_id: str = "") -> None:
        capacities = [
            i
            for i, row in enumerate(request.constraints)
            if row.id in {"机时", "总机时"} and row.unit in {"机时", "小时"}
        ]
        capacity = capacities[0] if len(capacities) == 1 else -1
        self._baseline, self._capacity = request, capacity
        # Keep both old Qt models alive until the views point at their replacements.
        variables = _ModelTable(request, capacity, variable_table=True)
        limits = _ModelTable(request, capacity, variable_table=False)
        limits.variable_names = variables.edits
        self._var_table.setModel(variables)
        self._con_table.setModel(limits)
        self._variables, self._limits = variables, limits
        with (
            QSignalBlocker(self._direction),
            QSignalBlocker(self._machine),
            QSignalBlocker(self._constant),
        ):
            self._direction.setCurrentIndex(0 if request.direction == "max" else 1)
            self._machine.setText(str(request.rhs[capacity]) if capacity >= 0 else "")
            self._constant.setText(str(request.constant))
        self._machine_row.setVisible(capacity >= 0)
        self._editor.show()
        self._example.hide()
        self.set_modeling_message("")
        self.set_revision_id(revision_id)
        variables.dataChanged.connect(self._changed)
        variables.dataChanged.connect(self._rename_column)
        limits.dataChanged.connect(self._changed)
        self.validate()
        self.modelChanged.emit()

    def resize_request(self, request: SolveRequest) -> None:
        with QSignalBlocker(self):
            self.set_model_request(request, self.revision_id)
        self._changed()

    def _rename_column(self, index: QModelIndex) -> None:
        if index.column() == 0:
            section = index.row() + 2
            self._limits.headerDataChanged.emit(Qt.Orientation.Horizontal, section, section)

    def set_imported_model(self, model: object) -> None:
        self.set_saved_model(model)

    def set_saved_model(self, problem: object) -> bool:
        """接收旧调用方传来的 LP。生产工作台在后台调用 restore_request。"""
        try:
            request = restore_request(problem)
        except ValueError as exc:
            self.set_modeling_message(str(exc))
            return False
        self.set_model_request(request)
        return True

    def validate(self) -> bool:
        if self._baseline is None:
            return False
        errors = self._variables.errors or self._limits.errors
        error = next(iter(errors.values()), "")
        if not error:
            try:
                if self._capacity >= 0:
                    _number(self._machine.text(), self._capacity, T.MODEL_MACHINE_HOURS)
                _number(self._constant.text(), 0, T.MODEL_CONST)
                for model, names, label in (
                    (self._variables, (v.id for v in self._baseline.variables), "变量"),
                    (self._limits, (c.id for c in self._baseline.constraints), "约束"),
                ):
                    seen: set[str] = set()
                    for i, original in enumerate(names):
                        name = model.edits.get((i, 0), original)
                        if name in seen:
                            raise ValueError(f"第 {i+1} 行的{label}名称“{name}”重复，请改名。")
                        seen.add(name)
                for row, variable in enumerate(self._baseline.variables):
                    lower = self._variables.numbers.get((row, 2), variable.lower)
                    upper = self._variables.numbers.get((row, 3), variable.upper)
                    if lower is not None and upper is not None and lower > upper:
                        raise ValueError(T.MODEL_VAR_BOUNDS.format(name=variable.id))
            except ValueError as exc:
                error = str(exc)
        self._error.setText(T.MODEL_INVALID + error if error else T.MODEL_VALID)
        set_property(self._error, "state", "bad" if error else "ok")
        for table in (self._var_table, self._con_table):
            set_property(table, "invalid", "true" if error else "false")
        return not error

    def to_request(self) -> tuple[SolveRequest | None, str]:
        base = self._baseline
        if base is None:
            return None, T.MODEL_EMPTY
        if not self.validate():
            return None, self._error.text()
        variables, objective = base.variables, base.objective
        if self._variables.edits:
            vs, obj = list(variables), list(objective)
            for (row, col), text in self._variables.edits.items():
                if col == 0:
                    vs[row] = replace(vs[row], id=text)
                elif col == 1:
                    vs[row] = replace(vs[row], unit=text)
            for (row, col), value in self._variables.numbers.items():
                if col == 2:
                    vs[row] = replace(vs[row], lower=value)
                elif col == 3:
                    vs[row] = replace(vs[row], upper=value)
                elif value is not None:
                    obj[row] = value
            variables, objective = tuple(vs), tuple(obj)
        rhs = list(base.rhs)
        constraints = list(base.constraints)
        for (row, col), raw_sense in self._limits.edits.items():
            if col == 0:
                constraints[row] = replace(constraints[row], id=raw_sense)
            elif col == 1:
                constraints[row] = replace(constraints[row], sense=_SENSES[raw_sense])
        if self._capacity >= 0:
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
        request = replace(
            base,
            variables=variables,
            objective=objective,
            matrix=tuple(matrix),
            constraints=tuple(constraints),
            rhs=tuple(rhs),
            direction="max" if self._direction.currentIndex() == 0 else "min",
            constant=float(self._constant.text()),
        )
        if len(variables) * len(constraints) > 10000 and len(linear_source(request)) > 500000:
            self._error.setText("模型超过 50 万字符，无法保存。请缩短数值或名称。")
            set_property(self._error, "state", "bad")
            return None, self._error.text()
        return request, ""
