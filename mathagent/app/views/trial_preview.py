"""Plain-text trial details shared by the two assistants."""

from collections.abc import Mapping
from itertools import zip_longest
from typing import Any


def score_text(value: object) -> str:
    if isinstance(value, Mapping):
        return "，".join(f"{name} = {score_text(number)}" for name, number in value.items())
    if isinstance(value, float):
        return f"{value:.8g}"
    return "—" if value is None else str(value)


def score_lines(scores: dict[str, Any]) -> list[str]:
    labels = {
        "状态": "状态",
        "objective": "目标值",
        "values": "变量值",
        "rss": "残差平方和",
        "parameters": "参数",
        "overshoot_pct": "超调率（%）",
        "settling_time": "稳定时间（秒）",
        "final_error": "终值误差",
    }
    return [
        f"{label}    {score_text(scores[key])}" for key, label in labels.items() if key in scores
    ]


def change_lines(doc: dict[str, Any], changes: dict[str, Any]) -> list[str]:
    """Keep input precision and name every changed variable or constraint row."""
    lines: list[str] = []
    captions = {
        "lower": "下界",
        "upper": "上界",
        "constraints": "约束",
        "matrix": "约束系数",
        "sense": "约束关系",
        "rhs": "约束右端值",
        "objective": "目标函数",
        "direction": "优化方向",
        "constant": "目标常数",
        "formula": "拟合公式",
    }
    directions = {"max": "最大化", "min": "最小化"}
    for key, new in changes.items():
        old = doc.get(key)
        if old == new:
            continue
        if key == "variables":
            for name, values in new.items():
                for title, a, b in zip(
                    ("初值", "下界", "上界"),
                    [*doc[key][name], "无限制", "无限制"],
                    [*values, "无限制", "无限制"],
                    strict=False,
                ):
                    if a != b:
                        lines.append(f"{name} · {title}   {a} → {b}")
        elif isinstance(new, list):
            names = doc.get("names", []) if key in ("lower", "upper", "objective") else []
            if key == "parameters":
                names = ["Kp", "Ki", "Kd"]
            for i, (a, b) in enumerate(zip_longest(old or [], new)):
                if a != b:
                    name = names[i] if names else f"第 {i+1} 行"
                    caption = captions.get(key, "")
                    if key in ("lower", "upper"):
                        a, b = ("无限制" if v in ("", None) else v for v in (a, b))
                    before = "无" if a is None else a
                    after = "无" if b is None else b
                    lines.append(f"{name} {caption}   {before} → {after}")
        elif key == "direction":
            lines.append(f"优化方向   {directions[doc[key]]} → {directions[new]}")
        else:
            lines.append(f"{captions[key]}   {doc.get(key, 0)} → {new}")
    if any(
        k in changes and changes[k] != doc.get(k)
        for k in ("objective", "direction", "constant", "formula")
    ):
        lines.append("目标已变更，前后指标不能直接比较。")
    return lines
