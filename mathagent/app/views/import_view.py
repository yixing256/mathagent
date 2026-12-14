"""从文件或粘贴内容预览排产表，完整校验成功后通知模型页。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.services_bridge import FileBridge
from mathagent.app.views.widgets import hint_row, make_card, section_title, set_property
from mathagent.core.contracts import ImportSpec
from mathagent.services.model_templates.production import (
    DEFAULT_COLUMN_MAP,
    ROLE_PRODUCT,
    ProductionImport,
)

EXAMPLE_CSV = "产品,每批利润,每批机时,最多能卖几批\n甲,3,1,2\n乙,2,1,3"


class ImportView(QWidget):
    modelReady = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._path: Path | None = None
        self._bridge = FileBridge(self)
        self._bridge.resultReady.connect(self._render)
        self._bridge.failed.connect(self._on_failed)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.IMPORT_TITLE, T.IMPORT_HINT)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.setSpacing(6)
        settings = QHBoxLayout()
        self._encoding = QComboBox()
        self._encoding.addItems(T.IMPORT_ENCODINGS)
        self._delimiter = QComboBox()
        self._delimiter.addItems(T.IMPORT_DELIMITERS)
        self._policy = QComboBox()
        self._policy.addItems(T.IMPORT_POLICIES)
        for label, combo in (
            (T.IMPORT_ENCODING, self._encoding),
            (T.IMPORT_DELIMITER, self._delimiter),
            (T.IMPORT_POLICY, self._policy),
        ):
            settings.addWidget(hint_row(label, combo))
            combo.currentIndexChanged.connect(self._invalidate)
        layout.addLayout(settings)

        mapping = QGridLayout()
        self._columns: dict[str, QComboBox] = {}
        for i, (role, column) in enumerate(DEFAULT_COLUMN_MAP.items()):
            combo = QComboBox()
            combo.addItem(column)
            combo.currentIndexChanged.connect(self._invalidate)
            self._columns[role] = combo
            mapping.addWidget(hint_row(T.IMPORT_COLUMN_LABELS[i], combo), i // 2, i % 2)
        layout.addLayout(mapping)

        buttons = QHBoxLayout()
        open_button = QPushButton(T.IMPORT_OPEN)
        open_button.clicked.connect(self._open_file)
        paste_button = QPushButton(T.IMPORT_PASTE)
        paste_button.clicked.connect(self._use_paste)
        preview_button = QPushButton(T.IMPORT_PREVIEW)
        preview_button.setObjectName("quietAction")
        preview_button.clicked.connect(lambda: self._run(check_all=False))
        load_button = QPushButton(T.IMPORT_LOAD)
        load_button.setObjectName("focalAction")
        load_button.setToolTip("校验所有数据行，并在线性表格中打开排产模型")
        load_button.clicked.connect(lambda: self._run(check_all=True))
        cancel_button = QPushButton(T.TOOLBAR_CANCEL)
        cancel_button.clicked.connect(self._invalidate)
        cancel_button.setEnabled(False)
        self._bridge.busyChanged.connect(cancel_button.setEnabled)
        self._bridge.busyChanged.connect(load_button.setDisabled)
        self._bridge.busyChanged.connect(preview_button.setDisabled)
        for button in (open_button, paste_button, preview_button, load_button, cancel_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.insertLayout(2, buttons)

        self._text = QPlainTextEdit()
        self._text.setObjectName("importText")
        self._text.setAccessibleName("CSV 原文")
        self._text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._text.setPlaceholderText(EXAMPLE_CSV)
        self._text.setPlainText(EXAMPLE_CSV)
        self._text.setMaximumHeight(90)
        self._text.textChanged.connect(self._invalidate)
        layout.insertWidget(3, self._text)
        self._source = QLabel()
        self._source.setWordWrap(True)
        self._source.hide()
        layout.insertWidget(4, self._source)

        layout.addWidget(section_title(T.IMPORT_PREVIEW))
        self._preview = QTableWidget()
        self._preview.setObjectName("dataGrid")
        self._preview.setAccessibleName(T.IMPORT_PREVIEW)
        self._preview.setAlternatingRowColors(True)
        self._preview.setShowGrid(False)
        self._preview.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._preview.verticalHeader().setVisible(False)
        self._preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._preview.setMinimumHeight(112)
        layout.addWidget(self._preview, 1)
        self._message = QLabel(T.IMPORT_EMPTY)
        self._message.setWordWrap(True)
        self._message.setTextFormat(Qt.TextFormat.PlainText)
        self._message.setObjectName("hint")
        layout.addWidget(self._message)
        root.addWidget(card)
        self._text.setToolTip("粘贴自己的数据以替换排产示例")
        self._first_show = True

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            if self._path is None and self._text.toPlainText() == EXAMPLE_CSV:
                self._run(check_all=False)

    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, T.IMPORT_OPEN, "", T.IMPORT_FILTER)
        if path:
            self.set_file(Path(path))

    def set_file(self, path: Path) -> None:
        self._path = path
        self._text.hide()
        self._source.setText(str(path))
        self._source.show()
        self._reset_columns()
        self._run(check_all=False)

    def _reset_columns(self) -> None:
        for role, combo in self._columns.items():
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem(DEFAULT_COLUMN_MAP[role])

    def _use_paste(self) -> None:
        self._path = None
        self._source.hide()
        self._text.show()
        self._text.setFocus()
        self._text.selectAll()
        self._reset_columns()
        self._invalidate()

    def _invalidate(self) -> None:
        self._bridge.cancel()
        self._preview.setRowCount(0)
        self._preview.setColumnCount(0)
        self._message.setText(T.IMPORT_REVIEW)
        set_property(self._message, "state", "")

    def _on_failed(self, message: str) -> None:
        self._preview.setRowCount(0)
        self._message.setText(message)
        set_property(self._message, "state", "bad")

    def _run(self, *, check_all: bool) -> None:
        spec = ImportSpec(
            encoding=("utf-8", "gbk")[self._encoding.currentIndex()],
            delimiter=(",", "\t", ";")[self._delimiter.currentIndex()],
            column_map={role: combo.currentText() for role, combo in self._columns.items()},
            missing_policy="skip_row" if self._policy.currentIndex() else "error",
        )
        self._message.setText(T.IMPORT_READING)
        set_property(self._message, "state", "")
        source = self._path if self._path is not None else self._text.toPlainText()
        self._bridge.read(source, spec, complete=check_all)

    def _render(self, result: ProductionImport) -> None:
        data = result.preview
        for role, combo in self._columns.items():
            name = result.spec.column_map[role]
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItems(list(data.header))
                if combo.findText(name) < 0:
                    combo.addItem(name)
                combo.setCurrentText(name)
        self._preview.setColumnCount(len(data.header))
        self._preview.setHorizontalHeaderLabels(list(data.header))
        self._preview.setRowCount(len(data.rows))
        errors = {(issue.data_row, issue.column): issue.message for issue in data.issues[:64]}
        numeric = {name for role, name in result.spec.column_map.items() if role != ROLE_PRODUCT}
        self._preview.clearSelection()
        for i, row in enumerate(data.rows):
            for j, value in enumerate(row.cells):
                item = QTableWidgetItem(value)
                if j < len(data.header) and data.header[j] in numeric:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                self._preview.setItem(i, j, item)
                if j < len(data.header) and (row.data_row, data.header[j]) in errors:
                    item.setToolTip(errors[row.data_row, data.header[j]])
                    item.setSelected(True)
        if data.issues:
            lines = [
                T.IMPORT_LOCATION.format(row=i.data_row or i.row, column=i.column, reason=i.message)
                for i in data.issues[:5]
            ]
            message = T.IMPORT_ISSUES.format(count=len(data.issues)) + "\n" + "\n".join(lines)
        elif result.complete:
            message = T.IMPORT_APPLIED.format(count=result.total_rows)
        else:
            message = T.IMPORT_SHOWN.format(count=len(data.rows))
        if result.skipped_rows:
            message += T.IMPORT_SKIPPED.format(count=result.skipped_rows)
        self._message.setText(message)
        set_property(self._message, "state", "bad" if data.issues else "ok")
        if result.problem is not None:
            self.modelReady.emit(result.problem)
