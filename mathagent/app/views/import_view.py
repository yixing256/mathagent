"""数据导入视图（B1 / C1）：编码、分隔符、前 8 行预览、完整校验。

预览与完整读取共用同一份解析配置（ImportSpec 思路），只是校验范围不同：
预览只保证已读行有效，第 9 行坏值必须由完整读取发现。
文件 IO 在 FileBridge 的 QRunnable 工作线程执行，GUI 线程只接文本
（00-base.md §6 / 10-role-ui.md §3）。
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QHBoxLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.services_bridge import FileBridge
from mathagent.app.views.widgets import hint_row, make_card, section_title, set_property

NUMERIC_HEADER = re.compile(
    r"利润|机时|上限|成本|收益|值|数量|需求|供给|price|cost|weight|cap|limit", re.IGNORECASE
)
EXAMPLE_CSV = "产品,每批利润,每批机时,订单上限\n甲,3,1,2\n乙,2,1,3"


@dataclass(frozen=True, slots=True)
class ImportResult:
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    issues: tuple[str, ...]
    total: int


def _finite(raw: str) -> bool:
    try:
        return math.isfinite(float(raw))
    except ValueError:
        return False


def parse_csv(
    text: str, delimiter: str = ",", *, check_all: bool = False, preview_rows: int = 8
) -> ImportResult:
    """纯内存解析；引号内分隔符由 csv 模块正确处理。"""
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    lines = [row for row in reader if any(cell.strip() for cell in row)]
    if not lines:
        return ImportResult((), (), (T.IMPORT_EMPTY,), 0)
    headers = tuple(header.strip() for header in lines[0])
    data = lines[1:]
    checked = data if check_all else data[:preview_rows]
    issues: list[str] = []
    for offset, row in enumerate(checked):
        line_no = offset + 2
        for col, header in enumerate(headers):
            if not NUMERIC_HEADER.search(header):
                continue
            value = row[col] if col < len(row) else ""
            if value.strip() and not _finite(value):
                issues.append(
                    T.IMPORT_BAD_CELL.format(
                        row=line_no, col=col + 1, header=header, value=value
                    )
                )
    shown = tuple(tuple(row) for row in data[:preview_rows])
    return ImportResult(headers, shown, tuple(issues), len(data))


class ImportView(QWidget):
    """三态：空数据 / 预览成功 / 完整读取（含字段错误定位）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bridge = FileBridge(self)
        self._bridge.textReady.connect(self._on_text_ready)
        self._bridge.failed.connect(self._on_failed)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.IMPORT_TITLE, T.IMPORT_HINT)

        self._encoding = QComboBox()
        self._encoding.addItem("UTF-8")
        self._encoding.addItem("GBK（中文 Excel）")
        layout.addWidget(hint_row(T.IMPORT_ENCODING, self._encoding))
        self._delimiter = QComboBox()
        self._delimiter.addItem("逗号 ,")
        self._delimiter.addItem("制表符 Tab")
        self._delimiter.addItem("分号 ;")
        layout.addWidget(hint_row(T.IMPORT_DELIMITER, self._delimiter))

        buttons = QWidget()
        button_row = QHBoxLayout(buttons)
        button_row.setContentsMargins(0, 0, 0, 0)
        button_row.setSpacing(8)
        open_button = QPushButton(T.IMPORT_OPEN)
        open_button.clicked.connect(self._open_file)
        preview_button = QPushButton(T.IMPORT_PREVIEW)
        preview_button.setObjectName("primaryButton")
        preview_button.clicked.connect(lambda: self._run(check_all=False))
        load_button = QPushButton(T.IMPORT_LOAD)
        load_button.clicked.connect(lambda: self._run(check_all=True))
        for button in (open_button, preview_button, load_button):
            button_row.addWidget(button)
        button_row.addStretch(1)
        layout.addWidget(buttons)

        self._text = QPlainTextEdit()
        self._text.setPlaceholderText(EXAMPLE_CSV)
        self._text.setPlainText(EXAMPLE_CSV)
        self._text.setMinimumHeight(92)
        layout.addWidget(self._text)

        layout.addWidget(section_title(T.IMPORT_PREVIEW))
        self._preview = QTableWidget()
        self._preview.verticalHeader().setVisible(False)
        self._preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._preview.setMinimumHeight(120)
        layout.addWidget(self._preview)

        self._message = QLabel(T.IMPORT_EMPTY)
        self._message.setObjectName("hint")
        self._message.setWordWrap(True)
        layout.addWidget(self._message)
        root.addWidget(card)
        root.addStretch(1)

    def _settings(self) -> tuple[str, str]:
        encoding = "utf-8" if self._encoding.currentIndex() == 0 else "gbk"
        delimiter = (",", "\t", ";")[self._delimiter.currentIndex()]
        return encoding, delimiter

    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, T.IMPORT_OPEN, "", "CSV 文件 (*.csv);;所有文件 (*)"
        )
        if not path:
            return
        encoding, _ = self._settings()
        self._message.setText("后台读取文件中…")
        self._bridge.read(Path(path), encoding)

    def _on_text_ready(self, text: str) -> None:
        self._text.setPlainText(text)
        self._run(check_all=False)

    def _on_failed(self, message: str) -> None:
        self._message.setText(T.RUN_FAILED.format(reason=message))
        set_property(self._message, "state", "bad")

    def _run(self, *, check_all: bool) -> None:
        _, delimiter = self._settings()
        result = parse_csv(self._text.toPlainText(), delimiter, check_all=check_all)
        self._render(result, check_all=check_all)

    def _render(self, result: ImportResult, *, check_all: bool) -> None:
        self._preview.setColumnCount(len(result.headers))
        self._preview.setHorizontalHeaderLabels(list(result.headers))
        self._preview.setRowCount(len(result.rows))
        for row_index, row in enumerate(result.rows):
            for col_index in range(len(result.headers)):
                value = row[col_index] if col_index < len(row) else ""
                item = QTableWidgetItem(value)
                bad = result.issues and any(
                    f"第 {row_index + 2} 行 第 {col_index + 1} 列" in issue
                    for issue in result.issues
                )
                if bad:
                    set_property(self._preview, "invalid", "true")
                self._preview.setItem(row_index, col_index, item)
        if not result.issues:
            set_property(self._preview, "invalid", "false")

        if check_all:
            message = T.IMPORT_OK.format(rows=result.total, issues=len(result.issues))
        else:
            message = T.IMPORT_PREVIEW_OK.format(
                shown=len(result.rows), total=result.total
            )
        if result.issues:
            message += "；" + "；".join(result.issues)
        self._message.setText(message)
        set_property(self._message, "state", "bad" if result.issues else "ok")
