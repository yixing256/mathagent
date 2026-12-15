"""Bounded, isolated evaluations. Nothing in this module can write a project."""

from __future__ import annotations

import json
import math
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any

from mathagent.core.book import Draft, family
from mathagent.core.dynamic_types import TimeResponse
from mathagent.core.lp_types import SolveOptions
from mathagent.services.documents import fields_source
from mathagent.services.model_script import parse_script
from mathagent.solvers import solve

ALLOWED = {
    "dynamic": ("parameters",),
    "fit": ("variables",),
    "linear": ("objective", "lower", "upper", "rhs"),
    "integer": ("objective", "lower", "upper", "rhs"),
    "nonlinear": ("variables",),
}


def metrics(solution: Any) -> dict[str, Any]:
    if isinstance(solution, TimeResponse):
        amplitude = abs(solution.target - solution.output[0])
        return {
            **solution.scores,
            "settling_time": solution.scores.get("settling_time"),
            "overshoot_pct": 100 * solution.scores["overshoot"] / amplitude if amplitude else None,
        }
    if solution.solve_status not in ("fitted", "optimal", "local_converged"):
        raise ValueError(f"试算未成功：{solution.solve_status}")
    return {
        k: getattr(solution, k)
        for k in ("objective", "rss", "parameters", "values")
        if hasattr(solution, k)
    }


@dataclass(frozen=True)
class Candidate:
    number: int
    source: str
    changes: dict[str, Any]
    scores: dict[str, Any]
    curve: TimeResponse | None


def revision(m: Draft) -> tuple[str, int, str, int]:
    return m.key, m.revision, m.dataset, m.version


class Trials:
    def __init__(
        self,
        draft: Draft,
        stop: Callable[[], bool],
        progress: Callable[[str], None],
        *,
        edit_serial: int = 0,
    ) -> None:
        self.draft = draft
        self.stop = stop
        self.progress = progress
        self.start = 0.0
        self.count = 0
        self.candidates: dict[int, Candidate] = {}
        self.chosen: Candidate | None = None
        self.version = revision(draft)
        self.edit_serial = edit_serial

    def check(self) -> None:
        if self.stop():
            raise InterruptedError("试算已停止")
        if self.start and monotonic() - self.start > 60:
            raise TimeoutError("试算已超过 60 秒，请缩小范围")

    def evaluate(self, changes: dict[str, Any]) -> Candidate:
        self.check()
        if not self.start:
            self.start = monotonic()
        if self.count >= 16:
            raise ValueError("试算次数达到上限")
        source = self.draft.source
        kind = family(source)
        if not changes and 0 in self.candidates:
            return self.candidates[0]
        if 0 not in self.candidates and changes:
            self.evaluate({})
            if self.count >= 16:
                raise ValueError("试算次数达到上限")
        if changes:
            if not changes.keys() <= set(ALLOWED.get(kind, ())):
                raise ValueError("包含不允许调整的字段")
            fields = tomllib.loads(source)
            if all(fields.get(key) == value for key, value in changes.items()):
                raise ValueError("候选与基准完全相同，请更改参数后试算")
            for k, value in changes.items():
                if k not in fields:
                    raise ValueError("只允许调整已有参数")
                if k == "variables":
                    if not isinstance(value, dict) or value.keys() != fields[k].keys():
                        raise ValueError("保持变量名不变")
                    for name, values in value.items():
                        if not isinstance(values, list) or values[1:] != fields[k][name][1:]:
                            raise ValueError("只能改变初值，保持变量边界不变")
                elif not isinstance(value, list) or len(value) != len(fields[k]):
                    raise ValueError("请给出相同长度的完整参数")
                if k == "parameters" and (
                    fields["mode"] != "pid"
                    or any(
                        type(x) not in (float, int) or not math.isfinite(x) or abs(x) > 1e5
                        for x in value
                    )
                ):
                    raise ValueError("只可试调 PID 参数，每个增益绝对值不超过 100000")
                fields[k] = value
            variables = fields.pop("variables", None)
            source = fields_source(fields)
            if variables:
                source += "[variables]\n" + fields_source(
                    {json.dumps(k, ensure_ascii=False): v for k, v in variables.items()}
                )
        model = parse_script(source).model
        if kind == "dynamic" and tomllib.loads(source)["mode"] != "pid":
            raise ValueError("请切换至 PID 控制后试算")
        n = self.count if changes else 0
        self.count += 1
        self.progress("正在复算基准" if n == 0 else f"正在试算候选 {n} / 15")
        result = solve(model, None if kind == "dynamic" else SolveOptions(time_limit_seconds=4))
        self.check()
        item = Candidate(
            n,
            source,
            changes,
            metrics(result),
            result if isinstance(result, TimeResponse) else None,
        )
        self.candidates[n] = item
        return item

    def propose(self, index: int) -> Candidate:
        self.check()
        if type(index) is not int or index <= 0 or index not in self.candidates:
            raise ValueError("候选不存在或无效")
        self.chosen = self.candidates[index]
        return self.chosen

    def tune(self, limit: float = 5) -> Candidate:
        if not 0 <= limit <= 100:
            raise ValueError("请输入 0 至 100 的超调百分比目标")
        base = self.candidates.get(0) or self.evaluate({})
        if not base.curve or base.scores["overshoot_pct"] is None:
            raise ValueError("需要 PID 模型，且目标与初始输出之差不能为零")
        p, i, d = tomllib.loads(self.draft.source)["parameters"]
        best: Candidate | None = None

        def rank(c: Candidate) -> tuple[float, ...]:
            assert c.curve
            s = c.scores
            time = s["settling_time"]
            return (
                max(0, s["overshoot_pct"] - limit),
                time if time is not None else c.curve.time[-1] * 2,
                abs(s["final_error"]),
                s["overshoot_pct"],
            )

        for a, b, c in (
            (0.7, 0.5, 1),
            (1, 0.5, 1),
            (1.4, 0.8, 1),
            (1.6, 1, 1),
            (0.9, 0.7, 1),
            (1.25, 1.25, 1),
            (2, 1.5, 1),
            (0.6, 0.3, 1),
            (1, 1.3, 0.5),
            (1.3, 0.7, 1.5),
            (1.1, 1.1, 1.1),
            (2, 0.8, 0.8),
        ):
            try:
                option = self.evaluate({"parameters": [a * (p or 1), b * (i or 0.1), c * d]})
            except (ArithmeticError, ValueError):
                continue
            if best is None or rank(option) < rank(best):
                best = option
        if best is None or rank(best) >= rank(base):
            raise ValueError("本轮未找到优于基准的候选，已保留原参数。")
        return self.propose(best.number)
