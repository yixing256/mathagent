"""排产模板测试（C 区块）：模型结构、单位、行序无关、常数项、坏数据。"""

from __future__ import annotations

from pathlib import Path

import pytest

from mathagent.core import units
from mathagent.core.contracts import ImportSpec
from mathagent.services.csv_import import TableData, TableRow, read_table
from mathagent.services.model_templates.production import (
    ModelBuildError,
    build_problem,
    default_spec,
)

DATA = Path(__file__).parent.parent / "data"


def load(filename: str, encoding: str = "utf-8") -> tuple[TableData, ImportSpec]:
    spec = default_spec(encoding)
    return read_table(DATA / filename, spec), spec


def test_baseline_model() -> None:
    """基准题：max 3x+2y，x+y≤4，0≤x≤2，0≤y≤3，单位齐全。"""
    table, spec = load("production.csv")
    problem = build_problem(table, spec, total_hours=4.0)
    assert problem.objective.direction == "max"
    assert problem.objective.coefficients == {"甲": 3.0, "乙": 2.0}
    assert problem.objective.constant == 0.0
    assert problem.objective.unit == units.WAN_YUAN
    assert len(problem.constraints) == 1
    cap = problem.constraints[0]
    assert cap.coefficients == {"甲": 1.0, "乙": 1.0}
    assert cap.sense == "<="
    assert cap.rhs == 4.0
    assert cap.unit == units.MACHINE_HOUR
    bounds = {v.id: (v.lower, v.upper) for v in problem.variables}
    assert bounds == {"甲": (0.0, 2.0), "乙": (0.0, 3.0)}
    assert all(v.unit == units.BATCH for v in problem.variables)


def test_swapped_rows_keep_product_binding() -> None:
    """乙排到甲前面：变量 id 与系数仍按产品绑定，不随行序错位。"""
    table, spec = load("production_swapped.csv")
    problem = build_problem(table, spec, total_hours=3.0)
    assert [v.id for v in problem.variables] == ["乙", "甲"]
    assert problem.objective.coefficients == {"乙": 2.0, "甲": 3.0}
    bounds = {v.id: (v.lower, v.upper) for v in problem.variables}
    assert bounds["甲"] == (0.0, 2.0)
    assert bounds["乙"] == (0.0, 3.0)


def test_fixed_income_kept_as_constant() -> None:
    """加 7 万元固定收入：系数不变，常数项 7（MATLAB 小题 09）。"""
    table, spec = load("production.csv")
    problem = build_problem(table, spec, total_hours=4.0, fixed_income=7.0)
    assert problem.objective.constant == 7.0
    assert problem.objective.coefficients == {"甲": 3.0, "乙": 2.0}


def test_hours_change_only_rhs() -> None:
    table, spec = load("production.csv")
    p4 = build_problem(table, spec, total_hours=4.0)
    p3 = build_problem(table, spec, total_hours=3.0)
    assert p4.constraints[0].rhs == 4.0
    assert p3.constraints[0].rhs == 3.0
    assert p4.objective == p3.objective


def test_bad_number_located() -> None:
    table, spec = load("bad_number.csv")
    with pytest.raises(ModelBuildError) as exc:
        build_problem(table, spec, total_hours=4.0)
    issues = exc.value.issues
    assert len(issues) == 1
    assert issues[0].kind == "bad_number"
    assert issues[0].data_row == 2
    assert issues[0].column == "每批利润"


def test_missing_value_located() -> None:
    table, spec = load("missing_value.csv")
    with pytest.raises(ModelBuildError) as exc:
        build_problem(table, spec, total_hours=4.0)
    assert any(i.kind == "missing_value" and i.column == "每批机时" for i in exc.value.issues)


def test_missing_column() -> None:
    table, spec = load("missing_column.csv")
    with pytest.raises(ModelBuildError) as exc:
        build_problem(table, spec, total_hours=4.0)
    assert any(i.kind == "missing_column" and i.column == "每批机时" for i in exc.value.issues)


def test_duplicate_product() -> None:
    table, spec = load("dup_product.csv")
    with pytest.raises(ModelBuildError) as exc:
        build_problem(table, spec, total_hours=4.0)
    assert any(i.kind == "duplicate_product" for i in exc.value.issues)


def test_header_only_table() -> None:
    table, spec = load("production.csv")
    empty = TableData(header=table.header, rows=(), issues=())
    with pytest.raises(ModelBuildError, match="没有任何产品行"):
        build_problem(empty, spec, total_hours=4.0)


def test_empty_product_name() -> None:
    """直接构造表格数据，覆盖建模层的产品名为空分支。"""
    spec = default_spec()
    table = TableData(
        header=("产品", "每批利润", "每批机时", "最多能卖几批"),
        rows=(TableRow(cells=("", "3", "1", "2"), source_row=2, data_row=1),),
        issues=(),
    )
    with pytest.raises(ModelBuildError) as exc:
        build_problem(table, spec, total_hours=4.0)
    assert any(i.kind == "empty_product" and i.data_row == 1 for i in exc.value.issues)


def test_partial_column_map_falls_back_to_defaults() -> None:
    """column_map 缺角色时回退默认列名，报错定位不得 KeyError。"""
    spec = ImportSpec(encoding="utf-8", column_map={})
    table = read_table(DATA / "bad_number.csv", spec)
    with pytest.raises(ModelBuildError) as exc:
        build_problem(table, spec, total_hours=4.0)
    assert any(i.kind == "bad_number" and i.column == "每批利润" for i in exc.value.issues)


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf"])
def test_non_finite_number_rejected(bad: str) -> None:
    """float() 能解析 nan/inf，但必须拒绝，否则模型被静默污染。"""
    spec = default_spec()
    table = TableData(
        header=("产品", "每批利润", "每批机时", "最多能卖几批"),
        rows=(TableRow(cells=("甲", bad, "1", "2"), source_row=2, data_row=1),),
        issues=(),
    )
    with pytest.raises(ModelBuildError) as exc:
        build_problem(table, spec, total_hours=4.0)
    assert any(i.kind == "bad_number" and i.column == "每批利润" for i in exc.value.issues)
