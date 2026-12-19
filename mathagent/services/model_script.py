"""Editable, declarative models shared by the editor and AI. No code execution."""

from __future__ import annotations

import csv
import json
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import numpy as np

from mathagent.core.dynamic_types import DynamicModel, number, vector
from mathagent.core.fit_types import CurveFitProblem, FitPlot
from mathagent.core.lp_types import Constraint, Problem, Variable
from mathagent.core.mip_types import MixedIntegerProblem
from mathagent.core.nonlinear_types import FormulaConstraint, NonlinearProblem
from mathagent.services.model_codec import ConstraintSense, Model
from mathagent.solvers.formula import Formula

EXAMPLES = {
    "降温曲线 · 公式拟合": """# 实验数据 · 时间与温度
kind = "fit"
x = [0, 1, 2, 3, 4, 5, 6, 8, 10, 12]
y = [92, 75, 64, 52, 45, 39, 36, 30, 26, 24]

# 指数衰减与环境温度
formula = "a * exp(-k * x) + b"

# 参数 = [初值, 下界, 上界]
[variables]
a = [60, 0, 120]
k = [0.18, 0, 2]
b = [20, 0, 40]""",
    "生产分配 · 线性规划": """# 每列对应一个变量，按声明顺序排列
kind = "linear"
names = ["甲", "乙"]
lower = [0, 0]
upper = [80, 90]
direction = "max"
objective = [45, 30]

# 每行对应一条约束
matrix = [[2, 1], [1, 2]]
sense = ["<=", "<="]
rhs = [120, 150]""",
    "车辆调度 · 整数规划": """# 运送至少 86 人，最小化租车费用
kind = "integer"
names = ["bus", "van"]
integer = ["bus", "van"]
lower = [0, 0]
upper = [3, 8]
direction = "min"
objective = [500, 210]
matrix = [[40, 12]]
sense = [">="]
rhs = [86]""",
    "箱体设计 · 非线性优化": """# 正方形底面，无盖，表面积不超过 48
kind = "nonlinear"
direction = "max"
objective = "w**2 * h"
constraints = [["w**2 + 4*w*h", "<=", 48]]

[variables]
w = [2, 0.1, 10]
h = [1, 0.1, 10]""",
    "闭环控制 · 动态仿真": """# dx/dt = A x + B u，y = C x + 偏置
kind = "dynamic"
a = [[-0.5]]
b = [0.5]
c = [1]
x0 = [0]
output_bias = 0
target = 1
dt = 0.05
steps = 400
limits = [0, 4]
mode = "pid"
parameters = [2.4, 0.8, 0]""",
}

GUIDE = """模型文档使用 TOML，每行一个字段，# 后是注释。
linear / integer：目标系数、边界、约束矩阵按 names 的顺序排列。
lower、upper 可分别省略，单个变量无界时对应位置填 ""，例如 upper = [10, ""]。
integer 与 binary 声明整数和 0/1 变量。
fit / nonlinear：变量为 [初值, 下界, 上界] 或 [初值]。所有全局字段放在 [variables] 前。
允许 + - * / **常数、exp、log、sin、cos。fit 可给非负 weights。约束为 [公式, 关系, 右端值]。
dynamic：1–8 阶单输入单输出系统。step 用 [幅值]，pid 用 [Kp, Ki, Kd]，
lqr 用 [Q 对角元…, R]，train 用 [初态扰动, 控制惩罚, 增益界]。dt 单位为秒。"""


@dataclass(frozen=True)
class ScriptModel:
    source: str
    model: Model
    fields: tuple[tuple[str, str], ...]


def _names(raw: object, key: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not all(
        isinstance(v, str) and v.strip() and len(v) <= 64 for v in raw
    ):
        raise ValueError(f"{key} 需要名称数组")
    if len(set(raw)) != len(raw):
        raise ValueError(f"{key} 存在重复名称")
    return tuple(raw)


def _sense(value: object) -> ConstraintSense:
    if value not in ("<=", "=", ">="):
        raise ValueError("关系须为 <=、= 或 >=")
    return cast(ConstraintSense, value)


def _array(raw: object, key: str, limit: int) -> list[object]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= limit:
        raise ValueError(f"{key} 需要 1 至 {limit} 项")
    return raw


def _expression(value: object, symbols: tuple[str, ...]) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise ValueError("公式应为 1 至 1024 个字符的字符串")
    Formula.compile(value, symbols)
    return value


def _linear(data: dict[str, object], mixed: bool, direction: Literal["min", "max"]) -> Model:
    names = _names(data.pop("names"), "names")
    size = len(names)
    if not 1 <= size <= 1000:
        raise ValueError("变量数须在 1 至 1000 之间")

    def bounds(key: str) -> tuple[float | None, ...]:
        if key not in data:
            return (None,) * size
        values = data.pop(key)
        if not isinstance(values, list) or len(values) != size:
            raise ValueError(f"{key} 需要 {size} 项")
        return tuple(None if v == "" else number(v, key) for v in values)

    low, high = bounds("lower"), bounds("upper")
    variables = tuple(Variable(name, lower=low[i], upper=high[i]) for i, name in enumerate(names))
    if any(a is not None and b is not None and a > b for a, b in zip(low, high, strict=True)):
        raise ValueError("变量下界不能超过上界")
    rows = _array(data.pop("matrix"), "matrix", 1000)
    senses = _array(data.pop("sense"), "sense", 1000)
    if len(senses) != len(rows):
        raise ValueError("sense 与 matrix 行数不一致")
    problem = Problem(
        variables,
        vector(data.pop("objective"), "objective", size),
        tuple(vector(row, f"matrix[{i}]", size) for i, row in enumerate(rows)),
        tuple(Constraint(f"c{i+1}", _sense(s)) for i, s in enumerate(senses)),
        vector(data.pop("rhs"), "rhs", len(rows)),
        direction,
        number(data.pop("constant", 0), "constant"),
    )
    if not mixed:
        return problem
    integer = _names(data.pop("integer", []), "integer")
    binary = _names(data.pop("binary", []), "binary")
    if (
        not (integer or binary)
        or set(integer) & set(binary)
        or not set(integer + binary) <= set(names)
    ):
        raise ValueError("请用 integer 或 binary 指定已有变量，且不能重复")
    return MixedIntegerProblem(problem, integer, binary)


def _formula_model(
    data: dict[str, object], fit: bool, direction: Literal["min", "max"], template: bool
) -> Model:
    raw = data.pop("variables")
    if not isinstance(raw, dict) or not 1 <= len(raw) <= 64:
        raise ValueError("请在 [variables] 下声明 1 至 64 个变量")
    variables: list[Variable] = []
    initial: list[float] = []
    for name, spec in raw.items():
        if not isinstance(spec, list) or len(spec) not in (1, 3):
            raise ValueError(f"{name} 需要 [初值] 或 [初值, 下界, 上界]")
        values = vector(spec, name, len(spec))
        if len(values) == 3 and not values[1] <= values[0] <= values[2]:
            raise ValueError(f"{name} 的初值须位于上下界之间")
        initial.append(values[0])
        variables.append(
            Variable(name, "", *values[1:]) if len(values) == 3 else Variable(name, lower=None)
        )
    symbols = tuple(raw)
    if fit:
        if data.get("x") == [] and data.get("y") == []:
            if not template:
                raise ValueError("请录入 x、y 样本或导入两列 CSV 后运行拟合")
            count = 0
        else:
            count = len(_array(data.get("x"), "x", 10000))
        weights = vector(data.pop("weights"), "weights", count) if "weights" in data else None
        if weights and (min(weights) < 0 or max(weights) <= 0):
            raise ValueError("权重应非负且至少一项为正")
        return CurveFitProblem(
            vector(data.pop("x"), "x", count),
            vector(data.pop("y"), "y", count),
            model="custom",
            formula=_expression(data.pop("formula"), ("x", *symbols)),
            parameters=tuple(variables),
            initial=initial,
            weights=weights,
        )
    constraints = []
    rows = data.pop("constraints", [])
    if not isinstance(rows, list) or len(rows) > 256:
        raise ValueError("constraints 需要至多 256 条约束")
    for i, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError("每条约束需要 [公式, 关系, 右端值]")
        constraints.append(
            FormulaConstraint(
                f"c{i+1}", _expression(row[0], symbols), _sense(row[1]), number(row[2], "rhs")
            )
        )
    return NonlinearProblem(
        tuple(variables),
        initial,
        _expression(data.pop("objective"), symbols),
        tuple(constraints),
        direction,
    )


def parse_script(source: str, *, template: bool = False) -> ScriptModel:
    if not 1 <= len(source.strip()) <= 500000:
        raise ValueError("模型需要 1 至 500000 个字符")
    try:
        data: dict[str, object] = tomllib.loads(source)
        fields = tuple((k, str(v)[:90]) for k, v in data.items())
        kind = data.pop("kind")
        model: Model
        if kind == "dynamic":
            model = DynamicModel.parse(data)
            return ScriptModel(source, model, fields)
        if kind not in ("linear", "integer", "fit", "nonlinear"):
            raise ValueError("kind 可选 linear、integer、fit、nonlinear 或 dynamic")
        direction = data.pop("direction") if kind != "fit" else "min"
        if direction not in ("min", "max"):
            raise ValueError("direction 须为 min 或 max")
        sense = cast(Literal["min", "max"], direction)
        if kind in ("linear", "integer"):
            model = _linear(data, kind == "integer", sense)
        else:
            model = _formula_model(data, kind == "fit", sense, template)
        if data:
            raise ValueError(f"无法识别字段 {next(iter(data))}，请检查字段名和位置")
        return ScriptModel(source, model, fields)
    except KeyError as exc:
        raise ValueError(f"缺少字段 {exc.args[0]}，请参照同类示例补充") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"请检查引号、数组和字段名 · {exc}") from exc
    except (RecursionError, OverflowError) as exc:
        raise ValueError("模型嵌套过深或数值超出范围") from exc


def fit_plot(model: CurveFitProblem, parameters: dict[str, float] | None = None) -> FitPlot:
    """Evaluate the same restricted expression on a dense display grid off the UI thread."""
    x, y = np.asarray(model.x), np.asarray(model.y)
    names = tuple(v.id for v in model.parameters)
    values = parameters or dict(zip(names, np.asarray(model.initial).tolist(), strict=True))
    grid = np.linspace(x.min(), x.max(), 320)
    formula = Formula.compile(model.formula, ("x", *names))
    curve, _ = formula.evaluate({"x": grid, **values}, differentiate=())
    left, low = x.min(), min(y.min(), curve.min())
    dx, dy = (x.max() - left) or 1.0, (max(y.max(), curve.max()) - low) or 1.0
    if not np.isfinite([dx, dy]).all():
        raise ValueError("坐标跨度过大，请缩放数据后绘图")
    return FitPlot(
        tuple(zip(((x - left) / dx).tolist(), ((y - low) / dy).tolist(), strict=True)),
        tuple(zip(((grid - left) / dx).tolist(), ((curve - low) / dy).tolist(), strict=True)),
        tuple(f"{left+dx*i/4:.3g}" for i in range(5)),
        tuple(f"{low+dy*i/4:.3g}" for i in range(5)),
    )


def read_samples(path: Path, source: str, stop: Callable[[], bool]) -> str:
    """Import an optional header followed by exactly two numeric columns."""
    if path.stat().st_size > 2_000_000:
        raise ValueError("请使用小于 2 MB 的两列 CSV")
    x: list[float] = []
    y: list[float] = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for line, row in enumerate(csv.reader(stream), 1):
            if stop():
                raise ValueError("已取消导入")
            if not row:
                continue
            if len(row) != 2 or len(x) >= 10000:
                raise ValueError(f"第 {line} 行需要两列，最多 10000 个样本")
            try:
                a, b = map(float, row)
            except ValueError as exc:
                if line == 1 and all(any(c.isalpha() for c in cell) for cell in row):
                    continue
                raise ValueError(f"第 {line} 行需要两个数值") from exc
            x.append(number(a, "x"))
            y.append(number(b, "y"))
    if not x:
        raise ValueError("CSV 缺少数值样本")
    data = tomllib.loads(source) if source.strip() else {"kind": "fit", "formula": ""}
    if data.get("kind") != "fit":
        raise ValueError("请先选择公式拟合模型")
    data.update(x=x, y=y)
    variables = data.pop("variables", {})
    if not isinstance(variables, dict):
        raise ValueError("variables 应是参数表，请先修正模型")
    lines = [f"{k} = {json.dumps(v,ensure_ascii=False)}" for k, v in data.items()]
    lines.append("[variables]")
    lines.extend(
        f"{json.dumps(k,ensure_ascii=False)} = {json.dumps(v)}" for k, v in variables.items()
    )
    if not variables:
        lines.append("# 参数名 = [初值, 下界, 上界]")
    return "\n".join(lines)
