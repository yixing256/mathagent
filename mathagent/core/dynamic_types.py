"""Serializable contracts for sampled controllers on continuous SISO state-space plants."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from itertools import pairwise
from typing import cast

from mathagent.core.contracts import JsonObject


def number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field} 必须是有限数字")
    try:
        converted = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} 超出有限数值范围") from exc
    if not math.isfinite(converted):
        raise ValueError(f"{field} 必须是有限数字")
    return converted


def vector(value: object, field: str, size: int) -> tuple[float, ...]:
    if not isinstance(value, list) or len(value) != size:
        raise ValueError(f"{field} 需要 {size} 个数")
    return tuple(number(v, field) for v in value)


def transfer_plant(
    numerator: list[float], denominator: list[float]
) -> tuple[tuple[tuple[float, ...], ...], tuple[float, ...], tuple[float, ...]]:
    """Return the controllable canonical realization, coefficients in descending powers."""
    n = len(denominator) - 1
    if not 1 <= n <= 8 or not 1 <= len(numerator) <= n:
        raise ValueError("输入 1–8 阶严格真有理传递函数（分子次数小于分母）")
    den = vector(denominator, "分母", n + 1)
    num = vector(numerator, "分子", len(numerator))
    if math.isclose(den[0], 0.0):
        raise ValueError("分母最高次项不能为零")
    first = tuple(number(-v / den[0], "归一化分母") for v in den[1:])
    other = tuple(tuple(float(j == i - 1) for j in range(n)) for i in range(1, n))
    b = (1.0,) + (0.0,) * (n - 1)
    c = (0.0,) * (n - len(num)) + tuple(number(v / den[0], "归一化分子") for v in num)
    return (first, *other), b, c


@dataclass(frozen=True, slots=True)
class DynamicModel:
    a: tuple[tuple[float, ...], ...]
    b: tuple[float, ...]
    c: tuple[float, ...]
    x0: tuple[float, ...]
    output_bias: float
    target: float
    dt: float
    steps: int
    limits: tuple[float, ...]
    mode: str
    parameters: tuple[float, ...]

    def document(self) -> JsonObject:
        return cast(JsonObject, json.loads(json.dumps(asdict(self), allow_nan=False)))

    @classmethod
    def parse(cls, raw: object) -> DynamicModel:
        if not isinstance(raw, dict) or set(raw) != set(cls.__dataclass_fields__):
            raise ValueError("模型字段与状态空间文档不一致")
        rows = raw["a"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 8:
            raise ValueError("A 必须是 1 至 8 阶方阵")
        n = len(rows)
        mode = raw["mode"]
        counts = {"step": 1, "pid": 3, "lqr": n + 1, "train": 3}
        if not isinstance(mode, str) or mode not in counts:
            raise ValueError("控制方式须为 step、pid、lqr 或 train")
        p = vector(raw["parameters"], "parameters", counts[mode])
        if mode == "lqr" and (min(p[:-1]) < 0 or p[-1] <= 0):
            raise ValueError("LQR 的 Q 对角元必须非负，R 必须为正")
        if mode == "train" and (n > 4 or min(p) <= 0):
            raise ValueError("策略训练支持最多四个状态；初态扰动幅度、控制惩罚及增益界必须为正")
        steps = raw["steps"]
        cap = 600 if mode == "train" else 20000
        if type(steps) is not int or not 2 <= steps <= cap:
            raise ValueError(f"步数须为 2 至 {cap} 的整数")
        dt = number(raw["dt"], "dt")
        bounds = vector(raw["limits"], "limits", 2)
        if dt <= 0 or not math.isfinite(dt * steps) or bounds[0] >= bounds[1]:
            raise ValueError("采样周期须为正且时域有限，控制下限须小于上限")
        return cls(
            tuple(vector(row, "A", n) for row in rows),
            vector(raw["b"], "B", n),
            vector(raw["c"], "C", n),
            vector(raw["x0"], "初态", n),
            number(raw["output_bias"], "输出偏置"),
            number(raw["target"], "目标"),
            dt,
            steps,
            bounds,
            mode,
            p,
        )


@dataclass(frozen=True, slots=True)
class TimeResponse:
    time: tuple[float, ...]
    output: tuple[float, ...]
    control: tuple[float, ...]
    target: float
    gain: tuple[float, ...]
    scores: dict[str, float]

    @property
    def solve_status(self) -> str:
        return "simulated"

    def document(self) -> JsonObject:
        return cast(JsonObject, json.loads(json.dumps(asdict(self), allow_nan=False)))

    @classmethod
    def parse(cls, raw: object) -> TimeResponse:
        if not isinstance(raw, dict) or set(raw) != set(cls.__dataclass_fields__):
            raise ValueError("时域结果字段无效")
        time = raw["time"]
        gains, scores = raw["gain"], raw["scores"]
        if not isinstance(time, list) or not 3 <= len(time) <= 20001:
            raise ValueError("时域采样数无效")
        if not isinstance(gains, list) or len(gains) > 8 or not isinstance(scores, dict):
            raise ValueError("控制策略或指标无效")
        ticks = vector(time, "时间", len(time))
        if not math.isclose(ticks[0], 0.0) or any(b <= a for a, b in pairwise(ticks)):
            raise ValueError("采样时刻必须从零严格递增")
        if any(not isinstance(k, str) for k in scores):
            raise ValueError("指标名称必须为文本")
        return cls(
            ticks,
            vector(raw["output"], "输出", len(time)),
            vector(raw["control"], "控制", len(time)),
            number(raw["target"], "目标"),
            vector(gains, "反馈增益", len(gains)),
            {k: number(v, k) for k, v in scores.items()},
        )
