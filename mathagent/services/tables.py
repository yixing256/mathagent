"""Source readers, immutable table revisions and field bindings for MathAgent."""

from __future__ import annotations

import csv
import io
import json
import math
import statistics
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook  # type: ignore[import-untyped]  # wheel lacks stubs
from openpyxl.utils.cell import range_boundaries  # type: ignore[import-untyped]  # no stubs
from scipy.io import loadmat, whosmat  # type: ignore[import-untyped]  # wheel lacks stubs

from mathagent.core.book import Dataset
from mathagent.services.documents import fields_source
from mathagent.services.model_script import EXAMPLES, parse_script

Stop = Callable[[], bool]
EMPTY = {"", "nan", "na", "n/a", "null", "-", "--"}
MAX_CELLS = 4_000_000


@dataclass(frozen=True)
class Options:
    encoding: str = "utf-8-sig"
    delimiter: str = ""
    header: bool = True
    skip: int = 0
    region: str = ""
    member: str = ""


def members(path: Path) -> list[str]:
    if path.suffix.lower() == ".xlsx":
        try:
            with ZipFile(path) as archive:
                if sum(f.file_size for f in archive.infolist()) > 512 * 1024**2:
                    raise ValueError("工作簿解压后超过 512 MiB，请拆分工作表")
            wb = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        except (BadZipFile, KeyError) as exc:
            raise ValueError("工作簿损坏或已加密，请另存为可读取的 XLSX") from exc
        try:
            return [sheet.title for sheet in wb.worksheets]
        finally:
            wb.close()
    if path.suffix.lower() == ".mat":
        try:
            return [
                name
                for name, shape, kind in whosmat(str(path))
                if len(shape) == 2
                and kind
                in (
                    "double",
                    "single",
                    "int8",
                    "uint8",
                    "int16",
                    "uint16",
                    "int32",
                    "uint32",
                    "int64",
                    "uint64",
                )
            ]
        except NotImplementedError as exc:
            raise ValueError("不支持 MAT 7.3，请另存为 7.2 或 CSV") from exc
        except (ValueError, IndexError) as exc:
            raise ValueError("MAT 文件格式异常，请另存为 4 至 7.2 版本或 CSV") from exc
    return []


def _json_rows(data: Any) -> Iterable[Sequence[Any]]:
    if isinstance(data, dict) and data and all(isinstance(v, list) for v in data.values()):
        yield list(data)
        if len({len(v) for v in data.values()}) != 1:
            raise ValueError("JSON 各列长度不同，请补齐缺失位置")
        yield from zip(*data.values(), strict=True)
    elif isinstance(data, list) and data and all(isinstance(v, dict) for v in data):
        keys = list(dict.fromkeys(k for row in data for k in row))
        yield keys
        for row in data:
            yield [row.get(k) for k in keys]
    elif isinstance(data, list) and all(isinstance(v, list) for v in data):
        yield from data
    else:
        raise ValueError("需要 JSON 记录数组、二维数组或等长列")


def read_table(source: Path | str, opt: Options, stop: Stop = lambda: False) -> Dataset:
    if stop():
        raise InterruptedError("读取已取消")
    try:
        return _read_table(source, opt, stop)
    except UnicodeError as exc:
        raise ValueError("无法按所选编码读取，请改用 UTF-8、GBK 或 UTF-16 后重新预览") from exc
    except csv.Error as exc:
        raise ValueError("表格格式错误，请检查分隔符、引号及字段长度") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 第 {exc.lineno} 行第 {exc.colno} 列格式错误") from exc


def _read_table(source: Path | str, opt: Options, stop: Stop) -> Dataset:
    name = source.stem if isinstance(source, Path) else "剪贴板"
    ext = source.suffix.lower() if isinstance(source, Path) else ""
    c1, r1, c2, r2 = 1, 1, 0, 0
    if opt.region:
        try:
            c1, r1, c2, r2 = range_boundaries(opt.region.upper())
        except ValueError as exc:
            raise ValueError("范围示例 B2:D20，请核对起止行列") from exc
        if not all((r1, c1, r2, c2)) or r2 < r1 or c2 < c1:
            raise ValueError("范围示例 B2:D20，请核对起止行列")

    def collect(rows: Iterable[Sequence[Any]], header: bool) -> Dataset:
        output: list[tuple[str, ...]] = []
        cols: tuple[str, ...] = ()
        for i, row in enumerate(rows, 1):
            if stop():
                raise InterruptedError("读取已取消")
            if r2 and i > r2:
                break
            if i < r1 + opt.skip:
                continue
            values = row[c1 - 1 : c2 or None]
            if not len(values):
                if c2 and len(row):
                    raise ValueError(f"第 {i} 行超出所选列范围，请检查数据")
                continue
            if any(isinstance(x, dict | list) for x in values):
                raise ValueError(f"第 {i} 行有嵌套数据，请展开后重试")
            cells = tuple("" if x is None else str(x) for x in values)
            if not cols:
                cols = (
                    tuple(v.strip() for v in cells)
                    if header
                    else tuple(f"列{j+1}" for j in range(len(cells)))
                )
                if header:
                    continue
            if len(cells) != len(cols):
                raise ValueError(
                    f"第 {i} 行需要 {len(cols)} 列，实际 {len(cells)} 列，请核对分隔符"
                )
            if len(cells) > 4096 or (len(output) + 1) * len(cells) > MAX_CELLS:
                raise ValueError("单表限 4096 列、400 万单元格，请缩小范围")
            output.append(cells)
        return Dataset(name, cols, tuple(output), note=opt.member or "导入")

    if isinstance(source, Path) and ext in (".xlsx", ".mat"):
        names = members(source)
        if not names or (opt.member and opt.member not in names):
            raise ValueError("未找到可用工作表或二维实数矩阵")
        member = opt.member or names[0]
        if ext == ".xlsx":
            wb = load_workbook(source, read_only=True, data_only=True, keep_links=False)
            try:
                return collect(wb[member].iter_rows(values_only=True), opt.header)
            finally:
                wb.close()
        shape = next(shape for name, shape, _ in whosmat(str(source)) if name == member)
        if math.prod(shape) > MAX_CELLS:
            raise ValueError("MAT 矩阵超过 400 万单元格，请先拆分或导出为 CSV")
        matrix = loadmat(str(source), variable_names=[member])[member]
        if matrix.dtype.kind not in "fiu":
            raise ValueError("请选择实数矩阵")
        return collect(matrix, False)
    if ext not in ("", ".txt", ".csv", ".tsv", ".json"):
        raise ValueError("请选择 CSV、TSV、TXT、XLSX、JSON 或 MAT 文件")
    with (
        source.open(encoding=opt.encoding, newline="")
        if isinstance(source, Path)
        else io.StringIO(source)
    ) as stream:
        if ext == ".json":
            if isinstance(source, Path) and source.stat().st_size > 100 * 1024**2:
                raise ValueError("JSON 超过 100 MiB，请先拆分或导出为 CSV")
            data = json.load(stream)
            return collect(
                _json_rows(data),
                not isinstance(data, list)
                or (bool(data) and isinstance(data[0], dict))
                or opt.header,
            )
        delimiter = opt.delimiter
        if not delimiter:
            sample = stream.read(8192)
            stream.seek(0)
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t| ").delimiter
            except csv.Error:
                delimiter = "\t" if "\t" in sample or ext == ".tsv" else ","
        if len(delimiter) != 1:
            raise ValueError("分隔符必须是单个字符")
        return collect(
            csv.reader(stream, delimiter=delimiter, strict=True, skipinitialspace=delimiter == " "),
            opt.header,
        )


def missing(v: str) -> bool:
    return v.strip().casefold() in EMPTY


def scalar(v: str, field: str, row: int) -> float:
    try:
        x = float(v)
        if math.isfinite(x):
            return x
    except ValueError:
        pass
    raise ValueError(f"第 {row} 行「{field}」不是有效数值，请修正或处理缺失值")


def profile(table: Dataset, index: int, stop: Stop = lambda: False) -> tuple[str, list[float]]:
    values = []
    absent = other = 0
    for i, row in enumerate(table.rows, 1):
        if i % 1024 == 0 and stop():
            raise InterruptedError
        v = row[index]
        if missing(v):
            absent += 1
        else:
            try:
                values.append(scalar(v, table.columns[index], i))
            except ValueError:
                other += 1
    info = f"数值 {len(values)}    缺失 {absent}    文本 {other}"
    if values:
        info += f"\n最小 {min(values):.5g}    最大 {max(values):.5g}"
        try:
            mean = statistics.fmean(values)
        except OverflowError:
            scale = max(map(abs, values))
            mean = statistics.fmean(v / scale for v in values) * scale
        info += f"\n均值 {mean:.5g}"
    if len(values) <= 500:
        return info, values
    # Keep both ends and each bucket's extrema in the order in which they occurred.
    # A fixed stride can miss a short excursion or erase a repeating signal entirely.
    points = [values[0]]
    interior = len(values) - 2
    for bucket in range(249):
        if stop():
            raise InterruptedError
        start = 1 + bucket * interior // 249
        end = 1 + (bucket + 1) * interior // 249
        positions = range(start, end)
        lo = min(positions, key=values.__getitem__)
        hi = max(positions, key=values.__getitem__)
        points.extend((values[min(lo, hi)], values[max(lo, hi)]))
    points.append(values[-1])
    return info, points


def transform(
    table: Dataset,
    index: int,
    action: str,
    value: str,
    stop: Stop = lambda: False,
    *,
    version: int | None = None,
) -> Dataset:
    rows = []
    count = 0
    for i, row in enumerate(table.rows, 1):
        if i % 1024 == 0 and stop():
            raise InterruptedError
        v = row[index]
        if action == "数值" and not missing(v):
            scalar(v, table.columns[index], i)
        if action in ("跳过缺失行", "填充缺失") and missing(v):
            count += 1
            if action == "跳过缺失行":
                continue
            if table.types and table.types[index] == "数值":
                scalar(value, table.columns[index], i)
            row = (*row[:index], value, *row[index + 1 :])
        rows.append(row)
    types = list(table.types or ("自动",) * len(table.columns))
    if action in ("数值", "文本"):
        types[index] = action
    return replace(
        table,
        version=version if version is not None else table.version,
        types=tuple(types),
        rows=tuple(rows),
        note=f"{table.columns[index]} · {action} {value} · 影响 {count} 行",
    )


def mapped(table: Dataset, binding: dict[str, str], source: str = "") -> str:
    fields = tomllib.loads(source) if source else {}
    kind = binding["kind"]
    if fields and fields.get("kind") != kind:
        raise ValueError("模型类型不同，请新建模型")

    def column_index(role: str, *, numeric: bool = False) -> int:
        key = binding.get(role, "")
        if key not in table.columns:
            raise ValueError(f"请选择「{role}」对应的数据列")
        j = table.columns.index(key)
        if numeric and table.types and table.types[j] == "文本":
            raise ValueError(f"{role} 需要数值列")
        return j

    def col(role: str) -> list[str]:
        j = column_index(role)
        return [row[j] for row in table.rows]

    def numbers(role: str) -> list[float]:
        j = column_index(role, numeric=True)
        return [scalar(row[j], binding[role], i) for i, row in enumerate(table.rows, 1)]

    if kind == "fit":
        if len(table.rows) > 10000:
            raise ValueError("拟合最多支持 10000 个样本，请缩小范围")
        fields = fields or {"kind": kind, "formula": "a*x+b", "variables": {"a": [1], "b": [0]}}
        fields.update(x=numbers("x"), y=numbers("y"))
        fields.pop("weights", None)
        if binding.get("weights"):
            fields["weights"] = numbers("weights")
    elif kind == "linear":
        # Each variable occupies one row. A constraint column has an explicit sense and RHS.
        if len(table.rows) > 1000:
            raise ValueError("线性规划最多支持 1000 个变量，请缩小范围")
        constraints = json.loads(binding["constraints"])
        if not isinstance(constraints, list) or not constraints:
            raise ValueError("请至少映射一个约束")
        fields.update(
            kind=kind,
            direction=binding["direction"],
            names=col("names"),
            objective=numbers("objective"),
            matrix=[numbers(k) for k in constraints],
            sense=[binding[k + "_sense"] for k in constraints],
            rhs=[scalar(binding[k + "_rhs"], "右端值", i) for i, k in enumerate(constraints, 1)],
        )
        for key in ("lower", "upper"):
            fields.pop(key, None)
            if binding.get(key):
                j = column_index(key, numeric=True)
                fields[key] = [
                    "" if not row[j].strip() else scalar(row[j], binding[key], i)
                    for i, row in enumerate(table.rows, 1)
                ]
    elif kind == "dynamic":
        fields = fields or tomllib.loads(list(EXAMPLES.values())[-1])
        try:
            row = int(binding.get("row", "1"))
        except ValueError as exc:
            raise ValueError("PID 参数行须为整数，从 1 开始") from exc
        if not 1 <= row <= len(table.rows):
            raise ValueError("PID 参数行超出范围")
        fields.update(
            mode="pid",
            parameters=[
                scalar(table.rows[row - 1][column_index(k, numeric=True)], binding[k], row)
                for k in ("Kp", "Ki", "Kd")
            ],
        )
    else:
        raise ValueError("请在模型搭建中补充此模型的字段")
    variables = fields.pop("variables", None)
    result = fields_source(fields)
    if variables:
        result += "[variables]\n" + fields_source(
            {json.dumps(k, ensure_ascii=False): v for k, v in variables.items()}
        )
    parse_script(result)
    return result
