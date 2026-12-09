"""排产题模板（C 区块第一版基准题）。

车间表：产品、每批利润、每批机时、最多能卖几批。
模型：max Σ利润·x + 固定收入，s.t. Σ机时·x ≤ 总机时，0 ≤ x ≤ 最多能卖几批。
允许半批等连续数量（连续线性规划，E 用 scipy linprog / highs-ds 求解）。

变量 id 直接绑定产品名：表里甲乙顺序换了，答案仍对应正确的产品。
目标里的常数项（固定收入）必须保留：加 7 万元时产量不变、利润多 7。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from mathagent.core import units
from mathagent.core.contracts import (
    Constraint,
    FieldIssue,
    ImportSpec,
    Objective,
    Problem,
    Variable,
)
from mathagent.services.csv_import import (
    PREVIEW_ROWS,
    CsvImportError,
    TableData,
    read_table,
    read_table_text,
)

ROLE_PRODUCT = "product"
ROLE_PROFIT = "profit_per_batch"
ROLE_HOURS = "hours_per_batch"
ROLE_MAX_BATCHES = "max_batches"

DEFAULT_COLUMN_MAP: dict[str, str] = {
    ROLE_PRODUCT: "产品",
    ROLE_PROFIT: "每批利润",
    ROLE_HOURS: "每批机时",
    ROLE_MAX_BATCHES: "最多能卖几批",
}


class ModelBuildError(Exception):
    """数据不足以建模。issues 交给 B 逐条显示给用户。"""

    def __init__(self, issues: tuple[FieldIssue, ...]) -> None:
        self.issues = issues
        super().__init__("；".join(f"第{i.row}行『{i.column}』{i.message}" for i in issues))


def default_spec(encoding: str = "utf-8") -> ImportSpec:
    return ImportSpec(encoding=encoding, column_map=dict(DEFAULT_COLUMN_MAP))


def build_problem(
    table: TableData,
    spec: ImportSpec,
    total_hours: float,
    fixed_income: float = 0.0,
    name: str = "车间排产",
    *,
    canceled: Callable[[], bool] | None = None,
) -> Problem:
    """把表变成 Problem。任何单元格问题都先报 FieldIssue，不产出半成品模型。

    total_hours 由用户在 B 的模型页填写（改 4 为 3 即第二道题）。
    fixed_income 是目标常数项（万元），默认 0。
    """
    issues: list[FieldIssue] = [
        issue
        for issue in table.issues
        if not (spec.missing_policy == "skip_row" and issue.kind == "missing_value")
    ]

    col_index: dict[str, int] = {}
    col_names: dict[str, str] = {}
    for role in (ROLE_PRODUCT, ROLE_PROFIT, ROLE_HOURS, ROLE_MAX_BATCHES):
        col_name = spec.column_map.get(role, DEFAULT_COLUMN_MAP[role])
        col_names[role] = col_name
        if col_name in table.header:
            col_index[role] = table.header.index(col_name)
        else:
            issues.append(
                FieldIssue(
                    row=1,
                    column=col_name,
                    message=f"缺少必需的列『{col_name}』",
                    kind="missing_column",
                )
            )
    if issues:
        raise ModelBuildError(tuple(issues))

    products: list[tuple[str, float, float, float]] = []
    seen_products: dict[str, int] = {}
    for row in table.rows:
        if canceled is not None and canceled():
            raise CsvImportError("导入已取消")
        product = row.cells[col_index[ROLE_PRODUCT]]
        if not product:
            issues.append(
                FieldIssue(
                    row=row.source_row,
                    column=col_names[ROLE_PRODUCT],
                    message="产品名是空的",
                    kind="empty_product",
                    data_row=row.data_row,
                )
            )
            continue
        if product in seen_products:
            issues.append(
                FieldIssue(
                    row=row.source_row,
                    column=col_names[ROLE_PRODUCT],
                    message=f"产品『{product}』重复（第 {seen_products[product]} 行已出现）",
                    kind="duplicate_product",
                    data_row=row.data_row,
                )
            )
            continue
        values: dict[str, float] = {}
        for role in (ROLE_PROFIT, ROLE_HOURS, ROLE_MAX_BATCHES):
            raw = row.cells[col_index[role]]
            try:
                value = float(raw)
            except ValueError:
                value = math.nan
            if not math.isfinite(value):
                # float() 会接受 nan / inf，必须显式拒绝，否则污染整个模型
                issues.append(
                    FieldIssue(
                        row=row.source_row,
                        column=col_names[role],
                        message=f"『{raw}』不是有效数字，请改成有限数值",
                        kind="bad_number",
                        data_row=row.data_row,
                    )
                )
            else:
                values[role] = value
        if len(values) == 3:
            seen_products[product] = row.data_row
            products.append(
                (product, values[ROLE_PROFIT], values[ROLE_HOURS], values[ROLE_MAX_BATCHES])
            )

    if issues:
        raise ModelBuildError(tuple(issues))
    if not products:
        raise ModelBuildError(
            (FieldIssue(row=1, column="产品", message="表里没有任何产品行", kind="empty_product"),)
        )

    variables = tuple(
        Variable(id=p, name=p, unit=units.BATCH, lower=0.0, upper=max_batches)
        for p, _profit, _hours, max_batches in products
    )
    objective = Objective(
        direction="max",
        coefficients={p: profit for p, profit, _hours, _max in products},
        constant=fixed_income,
        unit=units.WAN_YUAN,
    )
    capacity = Constraint(
        name="总机时",
        coefficients={p: hours for p, _profit, hours, _max in products},
        sense="<=",
        rhs=total_hours,
        unit=units.MACHINE_HOUR,
    )
    notes = (
        f"每批利润单位：{units.WAN_YUAN}；每批机时单位：{units.MACHINE_HOUR}；产量单位：{units.BATCH}",
        f"固定收入 {fixed_income} {units.WAN_YUAN} 计入目标常数项",
        "变量上界来自『最多能卖几批』列；允许连续（半批）产量",
    )
    return Problem(
        name=name, variables=variables, objective=objective, constraints=(capacity,), notes=notes
    )


@dataclass(frozen=True)
class ProductionImport:
    preview: TableData
    problem: Problem | None
    total_rows: int
    skipped_rows: int
    complete: bool
    spec: ImportSpec


def import_production(
    source: Path | str,
    spec: ImportSpec,
    *,
    complete: bool,
    canceled: Callable[[], bool] | None = None,
) -> ProductionImport:
    """文件和粘贴内容共用映射及模板。仅在全表校验通过后返回业务模型。"""
    limit = None if complete else PREVIEW_ROWS

    def read(config: ImportSpec, rows: int | None) -> TableData:
        if isinstance(source, Path):
            return read_table(source, config, rows, canceled=canceled)
        return read_table_text(source, config, rows, canceled=canceled)

    header = read(spec, 0).header
    selected = {**DEFAULT_COLUMN_MAP, **spec.column_map}
    if selected[ROLE_MAX_BATCHES] == DEFAULT_COLUMN_MAP[ROLE_MAX_BATCHES] and (
        selected[ROLE_MAX_BATCHES] not in header and "订单上限" in header
    ):
        selected[ROLE_MAX_BATCHES] = "订单上限"
    spec = replace(spec, column_map=selected)
    data = read(spec, limit)
    skipped = {
        issue.row
        for issue in data.issues
        if issue.kind == "missing_value" and spec.missing_policy == "skip_row"
    }
    try:
        if len(set(selected.values())) != len(selected):
            raise CsvImportError("每个建模字段需要选择独立的数据列")
        model = build_problem(data, spec, total_hours=4.0, canceled=canceled)
    except ModelBuildError as error:
        issues = error.issues
        model = None
    else:
        issues = ()
    preview = TableData(data.header, data.rows[:PREVIEW_ROWS], issues)
    return ProductionImport(
        preview, model if complete else None, len(data.rows), len(skipped), complete, spec
    )
