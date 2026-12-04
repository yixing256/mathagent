"""跨层数据契约（C 区块先行定义的最小版本）。

注意：按分工本文件最终由 A 统一维护；C、E 商量好后再改，B 的表单跟着更新。
C 在这里只定义导入与建模需要的结构：ImportSpec / FieldIssue / Problem。
所有层间数据一律用 dataclass，禁止裸 dict（11-role-core §1）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ObjectiveDirection = Literal["max", "min"]
ConstraintSense = Literal["<=", ">=", "=="]
MissingPolicy = Literal["error", "skip_row"]


@dataclass(frozen=True)
class FieldIssue:
    """一处可定位的数据问题。

    row 是文件物理行号（表头为第 1 行）；data_row 是数据行号（不含表头，
    整行空白不计），0 表示表头问题。message 里用数据行号，与用户数行的习惯一致。
    """

    row: int
    column: str
    message: str
    data_row: int = 0
    kind: Literal[
        "missing_value",
        "bad_number",
        "duplicate_column",
        "missing_column",
        "row_width",
        "duplicate_product",
        "empty_product",
    ] = "bad_number"


@dataclass(frozen=True)
class ImportSpec:
    """读表设置。预览与正式导入共用同一份 spec 与同一个读表函数。

    column_map：业务角色 -> 表内列名（如 "hours" -> "每批机时"）。
    missing_policy：缺值策略必须显式声明，禁止隐式填 0（11-role-core §3）。
    """

    encoding: str = "utf-8"
    delimiter: str = ","
    column_map: dict[str, str] = field(default_factory=dict)
    missing_policy: MissingPolicy = "error"


@dataclass(frozen=True)
class Variable:
    """一个决策变量。id 与产品绑定，行序变化不影响对应关系。"""

    id: str
    name: str
    unit: str
    lower: float | None = 0.0
    upper: float | None = None


@dataclass(frozen=True)
class Objective:
    """目标函数：direction + 系数 + 常数项（固定收入等必须保留）。"""

    direction: ObjectiveDirection
    coefficients: dict[str, float]
    constant: float = 0.0
    unit: str = ""


@dataclass(frozen=True)
class Constraint:
    """一条限制：coefficients · x  sense  rhs。"""

    name: str
    coefficients: dict[str, float]
    sense: ConstraintSense
    rhs: float
    unit: str = ""


@dataclass(frozen=True)
class Problem:
    """C 交给 E 的一道完整的题：变量、单位、目标、常数、每条限制和上下界。

    E 负责把它转成计算库的矩阵；求解后按变量 id（产品编号）返回答案。
    """

    name: str
    variables: tuple[Variable, ...]
    objective: Objective
    constraints: tuple[Constraint, ...]
    notes: tuple[str, ...] = ()
