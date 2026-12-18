"""Bounded, isolated evaluations. Nothing in this module can write a project."""

from __future__ import annotations

import json
import math
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from time import monotonic
from typing import Any

from mathagent.core.book import Draft
from mathagent.core.dynamic_types import DynamicModel, TimeResponse
from mathagent.core.lp_types import SolveOptions
from mathagent.services.documents import fields_source
from mathagent.services.model_script import ScriptModel, parse_script
from mathagent.services.solve_feedback import solve_hint, status_label
from mathagent.solvers import solve


class Permission(StrEnum):
    TUNE = "普通调参"
    EDIT = "模型修改"
    AUTO = "自动优化"


_TUNABLE = {
    "dynamic": ("parameters",),
    "fit": ("variables",),
    "nonlinear": ("variables",),
}
_LINEAR = ("lower", "upper", "matrix", "sense", "rhs", "objective", "direction", "constant")
_EDITABLE = {
    **_TUNABLE,
    "linear": _LINEAR,
    "integer": _LINEAR,
    "nonlinear": ("variables", "constraints", "objective", "direction"),
    "fit": ("variables", "formula"),
}


def _allowed(fields: dict[str, Any], permission: Permission) -> tuple[str, ...]:
    if fields.get("kind") == "dynamic" and fields.get("mode") != "pid":
        return ()
    policy = _EDITABLE if permission is Permission.EDIT else _TUNABLE
    return policy.get(str(fields.get("kind")), ())


def _changed_source(fields: dict[str, Any], changes: dict[str, Any], permission: Permission) -> str:
    if not changes.keys() <= set(_allowed(fields, permission)):
        raise ValueError("包含未授权字段。修改边界、约束或目标时请先选择「模型修改」。")
    if "variables" in changes:
        new = changes["variables"]
        old = fields["variables"]
        if not isinstance(new, dict) or not new or not new.keys() <= old.keys():
            raise ValueError("请提供已有变量的名称和完整参数")
        for name, values in new.items():
            if not isinstance(values, list) or len(values) not in (1, 3):
                raise ValueError("请提供 [初值] 或 [初值, 下界, 上界]")
            if permission is not Permission.EDIT and values[1:] != old[name][1:]:
                raise ValueError("本轮只允许改变初值。修改上下限请先选择「模型修改」。")
        # Preserve the original variable order even when the provider reorders keys.
        changes["variables"] = {**old, **new}
    if "parameters" in changes:
        gains = changes["parameters"]
        if (
            not isinstance(gains, list)
            or len(gains) != 3
            or any(type(x) not in (float, int) or not -1e5 <= x <= 1e5 for x in gains)
        ):
            raise ValueError("只可试调 PID 参数，每个增益绝对值不超过 100000")
    if all(k in fields and fields[k] == v for k, v in changes.items()):
        raise ValueError("候选与基准完全相同，请更改参数后试算")
    fields.update(changes)
    variables = fields.pop("variables", None)
    source = fields_source(fields)
    if variables:
        source += "[variables]\n" + fields_source(
            {json.dumps(k, ensure_ascii=False): v for k, v in variables.items()}
        )
    return source


def metrics(solution: Any) -> dict[str, Any]:
    if isinstance(solution, TimeResponse):
        amplitude = abs(solution.target - solution.output[0])
        return {
            **solution.scores,
            "settling_time": solution.scores.get("settling_time"),
            "overshoot_pct": 100 * solution.scores["overshoot"] / amplitude if amplitude else None,
        }
    if solution.solve_status not in ("fitted", "optimal", "local_converged"):
        raise ValueError("试算未成功。" + solve_hint(solution.solve_status))
    return {
        k: getattr(solution, k)
        for k in ("objective", "rss", "parameters", "values")
        if hasattr(solution, k)
    }


def solve_preview(
    script: ScriptModel, *, baseline: bool = False
) -> tuple[dict[str, Any], TimeResponse | None]:
    """Run only in a worker. Failed candidates must never reach confirmation."""
    options = None if isinstance(script.model, DynamicModel) else SolveOptions(time_limit_seconds=4)
    result = solve(script.model, options)
    if baseline and result.solve_status in ("infeasible", "unbounded", "numerical_failure"):
        return {"状态": status_label(result.solve_status)}, None
    return metrics(result), result if isinstance(result, TimeResponse) else None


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
        permission: Permission = Permission.TUNE,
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
        self.permission = permission

    @property
    def allowed(self) -> tuple[str, ...]:
        try:
            return _allowed(tomllib.loads(self.draft.source), self.permission)
        except ValueError:
            return ()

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
        if not changes and 0 in self.candidates:
            return self.candidates[0]
        changes = changes.copy()
        if changes:
            source = _changed_source(tomllib.loads(source), changes, self.permission)
        script = parse_script(source)
        if 0 not in self.candidates and changes:
            self.evaluate({})
            if self.count >= 16:
                raise ValueError("试算次数达到上限")
        n = self.count if changes else 0
        self.count += 1
        self.progress("正在复算基准" if n == 0 else f"正在试算候选 {n} / 15")
        scores, curve = solve_preview(script, baseline=not changes)
        self.check()
        item = Candidate(
            n,
            source,
            changes,
            scores,
            curve,
        )
        self.candidates[n] = item
        return item

    def propose(self, index: int) -> Candidate:
        self.check()
        if type(index) is not int or index <= 0 or index not in self.candidates:
            raise ValueError("候选不存在或无效")
        candidate = self.candidates[index]
        if self.permission is Permission.AUTO and not candidate.curve:
            base = self.candidates[0].scores
            key = "rss" if "rss" in candidate.scores else "objective"
            if key in base:
                old, new = base[key], candidate.scores[key]
                maximize = tomllib.loads(self.draft.source).get("direction") == "max"
                better = new > old if maximize else new < old
                if not better or math.isclose(new, old, rel_tol=1e-9, abs_tol=1e-12):
                    raise ValueError("试算没有改善原目标，已保留当前参数。")
        self.chosen = candidate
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
