"""读表测试（C 区块）。对照项目文档与 MATLAB 参考小题 10。"""

from __future__ import annotations

from pathlib import Path

import pytest
from mathagent.core.contracts import ImportSpec
from mathagent.services.csv_import import (
    PREVIEW_ROWS,
    CsvImportError,
    read_table,
    sniff_encoding,
)

DATA = Path(__file__).parent


def spec(encoding: str = "utf-8", **kwargs: object) -> ImportSpec:
    base = {
        "encoding": encoding,
        "column_map": {
            "product": "产品",
            "profit_per_batch": "每批利润",
            "hours_per_batch": "每批机时",
            "max_batches": "最多能卖几批",
        },
    }
    base.update(kwargs)
    return ImportSpec(**base)  # type: ignore[arg-type]


def test_preview_and_full_use_same_reader() -> None:
    """MATLAB 小题 10：预览 8 行首值 101，正式读取 12 行末值 112。"""
    s = spec(column_map={"second": "列二"})
    preview = read_table(DATA / "numbers12.csv", s, max_rows=PREVIEW_ROWS)
    full = read_table(DATA / "numbers12.csv", s)
    assert len(preview.rows) == 8
    assert preview.rows[0].cells[1] == "101"
    assert len(full.rows) == 12
    assert full.rows[-1].cells[1] == "112"
    assert preview.header == full.header
    assert not preview.issues and not full.issues


def test_bad_row9_reported_only_on_full_import() -> None:
    """前 8 行都对、第 9 个数据行填错：预览无问题，正式导入报出第 9 行。"""
    s = spec(column_map={"second": "列二"})
    preview = read_table(DATA / "bad_row9.csv", s, max_rows=PREVIEW_ROWS)
    assert not preview.issues
    full = read_table(DATA / "bad_row9.csv", s)
    assert len(full.issues) == 1
    issue = full.issues[0]
    assert issue.data_row == 9
    assert issue.row == 10  # 物理行号（表头为第 1 行）
    assert issue.column == "列二"
    assert issue.kind == "missing_value"
    assert "第 9 行" in issue.message


def test_utf8_bom(tmp_path: Path) -> None:
    p = tmp_path / "bom.csv"
    p.write_bytes((DATA / "production.csv").read_bytes().decode("utf-8").encode("utf-8-sig"))
    table = read_table(p, spec("utf-8-sig"))
    assert table.header[0] == "产品"
    assert not table.issues


def test_gbk(tmp_path: Path) -> None:
    p = tmp_path / "gbk.csv"
    p.write_bytes((DATA / "production.csv").read_text(encoding="utf-8").encode("gbk"))
    table = read_table(p, spec("gbk"))
    assert table.rows[0].cells[0] == "甲"
    assert table.rows[1].cells[0] == "乙"
    assert not table.issues


def test_sniff_encoding(tmp_path: Path) -> None:
    utf8 = tmp_path / "u.csv"
    utf8.write_bytes((DATA / "production.csv").read_bytes())
    assert sniff_encoding(utf8) == "utf-8-sig"  # 兼容无 BOM 的 utf-8
    gbk = tmp_path / "g.csv"
    gbk.write_bytes((DATA / "production.csv").read_text(encoding="utf-8").encode("gbk"))
    assert sniff_encoding(gbk) == "gbk"
    bom = tmp_path / "b.csv"
    bom.write_bytes((DATA / "production.csv").read_text(encoding="utf-8").encode("utf-8-sig"))
    assert sniff_encoding(bom) == "utf-8-sig"


def test_wrong_encoding_raises(tmp_path: Path) -> None:
    p = tmp_path / "g.csv"
    p.write_bytes((DATA / "production.csv").read_text(encoding="utf-8").encode("gbk"))
    with pytest.raises(CsvImportError, match="解码失败"):
        read_table(p, spec("utf-8"))


def test_messy_spaces_and_quoted_comma() -> None:
    table = read_table(DATA / "messy.csv", spec())
    assert table.header == ("产品", "每批利润", "每批机时", "最多能卖几批")
    assert table.rows[0].cells[0] == "甲, 加强型"  # 引号内逗号不分列
    assert not table.issues


def test_duplicate_column() -> None:
    table = read_table(DATA / "dup_header.csv", spec())
    assert any(i.kind == "duplicate_column" and i.column == "每批机时" for i in table.issues)


def test_missing_value_error_policy() -> None:
    table = read_table(DATA / "missing_value.csv", spec())
    issues = [i for i in table.issues if i.kind == "missing_value"]
    assert len(issues) == 1
    assert issues[0].data_row == 2
    assert issues[0].column == "每批机时"
    assert len(table.rows) == 2  # error 策略保留行，交给建模层拒绝


def test_missing_value_skip_row_policy() -> None:
    s = spec(missing_policy="skip_row")
    table = read_table(DATA / "missing_value.csv", s)
    assert len(table.rows) == 1
    assert table.rows[0].cells[0] == "甲"
    assert any(i.kind == "missing_value" for i in table.issues)  # 策略显式记录，不静默


def test_row_width_mismatch(tmp_path: Path) -> None:
    p = tmp_path / "ragged.csv"
    p.write_text("产品,每批利润\n甲,3,多余\n", encoding="utf-8")
    table = read_table(p, spec())
    assert any(i.kind == "row_width" and i.data_row == 1 for i in table.issues)


def test_empty_file(tmp_path: Path) -> None:
    p = tmp_path / "empty.csv"
    p.write_text("", encoding="utf-8")
    with pytest.raises(CsvImportError, match="空的"):
        read_table(p, spec())


def test_unsupported_encoding() -> None:
    with pytest.raises(CsvImportError, match="不支持的编码"):
        read_table(DATA / "production.csv", spec("latin-1"))


def test_invalid_delimiter() -> None:
    with pytest.raises(CsvImportError, match="分隔符必须是单个字符"):
        read_table(DATA / "production.csv", spec(delimiter="::"))


def test_empty_header_cell(tmp_path: Path) -> None:
    p = tmp_path / "emptycol.csv"
    p.write_text(",每批利润\n甲,3\n", encoding="utf-8")
    table = read_table(p, spec())
    assert any(i.kind == "missing_column" and i.row == 1 for i in table.issues)


def test_sniff_unknown_encoding(tmp_path: Path) -> None:
    p = tmp_path / "binary.csv"
    p.write_bytes(b"\xff\xff\xff")
    with pytest.raises(CsvImportError, match="无法识别文件编码"):
        sniff_encoding(p)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CsvImportError, match="无法读取文件"):
        read_table(tmp_path / "不存在.csv", spec())


def test_blank_lines_skipped(tmp_path: Path) -> None:
    p = tmp_path / "blanks.csv"
    p.write_text(
        "产品,每批利润,每批机时,最多能卖几批\n甲,3,1,2\n\n   ,,,\n乙,2,1,3\n", encoding="utf-8"
    )
    table = read_table(p, spec())
    assert len(table.rows) == 2
    assert table.rows[1].data_row == 2  # 空白行不占数据行号
    assert table.rows[1].source_row == 5  # 物理行号仍可定位
    assert not table.issues
