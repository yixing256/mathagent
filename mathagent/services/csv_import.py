"""中文 CSV 读表（C 区块）。

预览与正式导入共用同一个 read_table：预览只是限制行数（学 MATLAB
TextImportOptions/preview 的做法），保证切换编码、改选列时前后读到的东西一致。

文件 IO 显式 encoding，禁止依赖系统默认 GBK（00-base §6）。
只使用标准库 csv，不引入白名单外依赖。
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from mathagent.core.contracts import FieldIssue, ImportSpec

SUPPORTED_ENCODINGS = ("utf-8", "utf-8-sig", "gbk")
PREVIEW_ROWS = 8


class CsvImportError(Exception):
    """文件级错误（打不开、编码不对）。单元格级问题走 FieldIssue 列表。"""


@dataclass(frozen=True)
class TableRow:
    """一行数据。source_row 是文件物理行号（表头为第 1 行），data_row 是数据行号。"""

    cells: tuple[str, ...]
    source_row: int
    data_row: int


@dataclass(frozen=True)
class TableData:
    header: tuple[str, ...]
    rows: tuple[TableRow, ...]
    issues: tuple[FieldIssue, ...]


def sniff_encoding(path: Path) -> str:
    """先试 utf-8-sig（兼容带 BOM 与不带 BOM），再试 gbk，返回第一个能解码的编码。

    注意顺序：带 BOM 的文件用纯 utf-8 也能解码，但 BOM 会留在首列名里，
    所以必须先试 utf-8-sig。用户可在 B 的界面手动改选；此函数只给初始建议。
    """
    for enc in ("utf-8-sig", "gbk"):
        try:
            with path.open(encoding=enc) as source:
                while source.read(64 * 1024):
                    pass
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            raise CsvImportError(f"无法读取文件：{path}") from exc
        return enc
    raise CsvImportError(
        f"无法识别文件编码：{path.name}（已尝试 {', '.join(SUPPORTED_ENCODINGS)}）"
    )


def read_table(
    path: Path,
    spec: ImportSpec,
    max_rows: int | None = None,
    *,
    canceled: Callable[[], bool] | None = None,
) -> TableData:
    """读表唯一入口。max_rows=PREVIEW_ROWS 即预览，None 即正式导入。

    检查项：重复列名、行列数不齐、映射列缺值。缺值策略由 spec.missing_policy
    显式声明：error 记 FieldIssue；skip_row 丢弃该行（不隐式填 0）。
    """
    if spec.encoding not in SUPPORTED_ENCODINGS:
        raise CsvImportError(
            f"不支持的编码：{spec.encoding}（支持 {', '.join(SUPPORTED_ENCODINGS)}）"
        )
    if len(spec.delimiter) != 1:
        raise CsvImportError(f"分隔符必须是单个字符，收到：{spec.delimiter!r}")
    if max_rows is not None and max_rows < 0:
        raise CsvImportError("预览行数不能为负数")
    encoding = "utf-8-sig" if spec.encoding == "utf-8" else spec.encoding
    try:
        with path.open(encoding=encoding, newline="") as source:
            return _read_rows(source, spec, max_rows, path.name, canceled)
    except csv.Error as exc:
        raise CsvImportError(f"CSV 格式错误（{path.name}）：{exc}") from exc
    except UnicodeDecodeError as exc:
        raise CsvImportError(
            f"用 {spec.encoding} 解码失败，请换一种编码再预览（{path.name}）"
        ) from exc
    except OSError as exc:
        raise CsvImportError(f"无法读取文件：{path}") from exc


def read_table_text(
    text: str,
    spec: ImportSpec,
    max_rows: int | None = None,
    *,
    canceled: Callable[[], bool] | None = None,
) -> TableData:
    """对粘贴的文本使用和文件相同的 CSV 解析与行列校验。"""
    try:
        return _read_rows(
            io.StringIO(text.removeprefix("\ufeff"), newline=""),
            spec,
            max_rows,
            "粘贴内容",
            canceled,
        )
    except csv.Error as exc:
        raise CsvImportError(f"CSV 格式错误：{exc}") from exc


def _read_rows(
    source: TextIO,
    spec: ImportSpec,
    max_rows: int | None,
    name: str,
    canceled: Callable[[], bool] | None,
) -> TableData:
    reader = csv.reader(source, delimiter=spec.delimiter, strict=True)
    issues: list[FieldIssue] = []

    try:
        raw_header = next(reader)
    except StopIteration:
        raise CsvImportError(f"文件是空的：{name}") from None
    header = tuple(name.strip() for name in raw_header)

    seen: dict[str, int] = {}
    for idx, name in enumerate(header):
        if not name:
            issues.append(
                FieldIssue(
                    row=1, column=f"第{idx + 1}列", message="列名为空", kind="missing_column"
                )
            )
        elif name in seen:
            issues.append(
                FieldIssue(
                    row=1,
                    column=name,
                    message=f"列名重复（第 {seen[name] + 1} 列与第 {idx + 1} 列同名）",
                    kind="duplicate_column",
                )
            )
        else:
            seen[name] = idx

    mapped_cols = {col: idx for col, idx in seen.items() if col in set(spec.column_map.values())}

    rows: list[TableRow] = []
    prev_line = reader.line_num
    data_row = 0
    while max_rows is None or data_row < max_rows:
        if canceled is not None and canceled():
            raise CsvImportError("导入已取消")
        record = next(reader, None)
        if record is None:
            break
        start_row = prev_line + 1
        prev_line = reader.line_num
        if not record or all(cell.strip() == "" for cell in record):
            continue  # 整行空白不算数据行
        data_row += 1
        if len(record) != len(header):
            issues.append(
                FieldIssue(
                    row=start_row,
                    column="整行",
                    message=f"第 {data_row} 行有 {len(record)} 列，表头有 {len(header)} 列，对不齐",
                    kind="row_width",
                    data_row=data_row,
                )
            )
            continue
        cells = tuple(cell.strip() for cell in record)
        row_issues: list[FieldIssue] = []
        for col, idx in mapped_cols.items():
            if cells[idx] == "":
                row_issues.append(
                    FieldIssue(
                        row=start_row,
                        column=col,
                        message=f"第 {data_row} 行的『{col}』是空的，请补一个数",
                        kind="missing_value",
                        data_row=data_row,
                    )
                )
        if row_issues:
            issues.extend(row_issues)
            if spec.missing_policy == "skip_row":
                continue
        rows.append(TableRow(cells=cells, source_row=start_row, data_row=data_row))

    return TableData(header=header, rows=tuple(rows), issues=tuple(issues))
