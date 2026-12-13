"""Editable task fields for the five model document families."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from typing import Any

from mathagent.services.model_script import ScriptModel, parse_script

FORMULAS = {
    "直线": ("a*x + b", {"a": "1", "b": "0"}),
    "二次多项式": ("a*x**2 + b*x + c", {"a": "1", "b": "0", "c": "0"}),
    "指数衰减": ("a*exp(-k*x) + b", {"a": "1", "k": "0.1", "b": "0"}),
    "对数曲线": ("a*log(x) + b", {"a": "1", "b": "0"}),
    "正弦曲线": ("a*sin(w*x + p) + b", {"a": "1", "w": "1", "p": "0", "b": "0"}),
}
CONTROLLERS = {
    "step": ("阶跃输入", "幅值", "1"),
    "pid": ("PID 控制", "Kp, Ki, Kd", "1, 0.2, 0"),
    "lqr": ("LQR 反馈", "Q 对角元, R", "1, 1"),
    "train": ("策略训练", "扰动, 惩罚, 增益界", "1, 0.1, 5"),
}
PLANTS = {
    "一阶系统": {"a": "-1", "b": "1", "c": "1", "x0": "0"},
    "二阶系统": {"a": "0, 1; -1, -1", "b": "0, 1", "c": "1, 0", "x0": "0, 0"},
}
DOMAINS = ("连续", "整数", "二元")
SENSES = ("<=", "=", ">=")


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _number(value: str) -> str:
    # Keep incomplete edits visible in the document. Only numeric tokens can be bare.
    value = value.strip()
    value = re.sub(r"^([+-]?)\.(?=\d)", r"\g<1>0.", value)
    value = re.sub(r"(?<=\d)\.$", ".0", value)
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", value):
        return value
    return _quote(value)


def _array(values: list[str]) -> str:
    return "[" + ", ".join(values) + "]"


def _vector(text: str) -> str:
    return _array([_number(v) for v in text.replace("，", ",").split(",")]) if text else "[]"


def _join(values: list[Any]) -> str:
    return ", ".join(map(str, values))


@dataclass
class Blueprint:
    """Rows in display order. Blank bounds represent an unbounded variable."""

    kind: str
    fields: dict[str, str] = field(default_factory=dict)
    variables: list[list[str]] = field(default_factory=list)
    constraints: list[list[str]] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)

    @property
    def linear(self) -> bool:
        return self.kind in ("linear", "integer")

    def set_curve(self, name: str) -> None:
        expression, defaults = FORMULAS[name]
        self.fields["formula"] = expression
        existing = {row[0]: row for row in self.variables}
        self.variables = [
            existing.get(key, [key, value, "", ""]) for key, value in defaults.items()
        ]

    def set_controller(self, mode: str) -> None:
        self.fields["mode"] = mode
        values = CONTROLLERS[mode][2]
        if mode == "lqr":
            values = "1, " * self.fields["a"].count(";") + values
        self.fields["parameters"] = values

    def add_variable(self, domain: str = "连续") -> None:
        prefix = "p" if self.kind == "fit" else "x"
        names = {v[0] for v in self.variables}
        name = next(f"{prefix}{n}" for n in range(1, len(names) + 2) if f"{prefix}{n}" not in names)
        if self.linear:
            low = "0" if not names or self.variables[0][1] else ""
            high = "10" if not names or self.variables[0][2] else ""
            self.variables.append(
                [name, low, "1" if high and domain == "二元" else high, "1", domain]
            )
            for row in self.constraints:
                row[0] = row[0] + ", 0" if row[0] else "1"
        else:
            self.variables.append([name, "1", "", ""])

    def remove_variable(self, index: int) -> None:
        self.variables.pop(index)
        if self.linear:
            for row in self.constraints:
                values = row[0].replace("，", ",").split(",")
                if index < len(values):
                    values.pop(index)
                row[0] = _join([value.strip() for value in values])

    def source(self) -> str:
        fields = self.fields
        lines = list(self.comments)
        if self.linear:
            self.kind = "integer" if any(v[4] != "连续" for v in self.variables) else "linear"
        lines.append(f"kind = {_quote(self.kind)}")
        if "direction" in fields:
            lines.append("direction = " + _quote(fields["direction"]))
        if self.linear:
            lines.append("names = " + _array([_quote(v[0]) for v in self.variables]))
            for index, key in ((1, "lower"), (2, "upper"), (3, "objective")):
                column = [v[index] for v in self.variables]
                if any(column) or key == "objective":
                    lines.append(key + " = " + _array([_number(v) for v in column]))
            for key, domain in (("integer", "整数"), ("binary", "二元")):
                names = [_quote(v[0]) for v in self.variables if v[4] == domain]
                if names:
                    lines.append(key + " = " + _array(names))
            lines.extend(
                (
                    "constant = " + _number(fields["constant"]),
                    "matrix = " + _array([_vector(row[0]) for row in self.constraints]),
                    "sense = " + _array([_quote(row[1]) for row in self.constraints]),
                    "rhs = " + _array([_number(row[2]) for row in self.constraints]),
                )
            )
        elif self.kind == "dynamic":
            rows = fields["a"].replace("；", ";").split(";")
            lines.append("a = " + _array([_vector(row) for row in rows]))
            for key in ("b", "c", "x0", "limits", "parameters"):
                lines.append(key + " = " + _vector(fields[key]))
            for key in ("output_bias", "target", "dt", "steps"):
                lines.append(key + " = " + _number(fields[key]))
            lines.append("mode = " + _quote(fields["mode"]))
        else:
            if self.kind == "fit":
                lines.append("formula = " + _quote(fields["formula"]))
                for key in ("x", "y", "weights"):
                    if key != "weights" or fields[key]:
                        lines.append(key + " = " + _vector(fields[key]))
            else:
                lines.append("objective = " + _quote(fields["objective"]))
                rows = [
                    _array([_quote(expr), _quote(sense), _number(rhs)])
                    for expr, sense, rhs in self.constraints
                ]
                lines.append("constraints = " + _array(rows))
            lines.extend(("", "[variables]"))
            for name, initial, low, high in self.variables:
                values = [initial, low, high] if low or high else [initial]
                lines.append(_quote(name) + " = " + _array([_number(v) for v in values]))
        return "\n".join(lines)


def new_blueprint(kind: str) -> Blueprint:
    if kind in ("linear", "integer"):
        sheet = Blueprint(kind, {"direction": "max", "constant": "0"})
        sheet.add_variable("整数" if kind == "integer" else "连续")
        sheet.constraints.append(["1", "<=", "10"])
        return sheet
    if kind == "nonlinear":
        return Blueprint(kind, {"direction": "min", "objective": "x1**2"}, [["x1", "1", "", ""]])
    if kind == "fit":
        sheet = Blueprint(kind, {"x": "", "y": "", "weights": ""})
        sheet.set_curve("直线")
        return sheet
    if kind != "dynamic":
        raise ValueError("请选择一种模型类型")
    return Blueprint(
        kind,
        {
            **PLANTS["一阶系统"],
            "output_bias": "0",
            "target": "1",
            "limits": "-10, 10",
            "dt": "0.05",
            "steps": "200",
            "mode": "step",
            "parameters": "1",
        },
    )


def read_blueprint(document: str | ScriptModel) -> Blueprint:
    """Validate first so a conversion never silently discards unknown model fields."""
    if isinstance(document, str):
        document = parse_script(document, template=True)
    source = document.source
    data = tomllib.loads(source)
    sheet = Blueprint(data["kind"])
    # Keep comments on their original model even when tasks are reordered.
    tokens = re.finditer(
        r'''"""[\s\S]*?"""|'{3}[\s\S]*?'{3}|"(?:[^"\\]|\\.)*"|'[^']*'|#[^\n]*''', source
    )
    sheet.comments = [match[0] for match in tokens if match[0].startswith("#")]
    if sheet.kind == "dynamic":
        sheet.fields = {
            key: _join(value) if isinstance(value, list) else str(value)
            for key, value in data.items()
            if key not in ("a", "kind")
        }
        sheet.fields["a"] = "; ".join(_join(row) for row in data["a"])
        return sheet
    if sheet.linear:
        sheet.fields = {"direction": data["direction"], "constant": str(data.get("constant", 0))}
        types = {name: "整数" for name in data.get("integer", [])}
        types.update({name: "二元" for name in data.get("binary", [])})
        for i, name in enumerate(data["names"]):
            values = [
                str(data[key][i]) if key in data else "" for key in ("lower", "upper", "objective")
            ]
            sheet.variables.append([name, *values, types.get(name, "连续")])
        for i, row in enumerate(data["matrix"]):
            sheet.constraints.append([_join(row), data["sense"][i], str(data["rhs"][i])])
        return sheet
    for name, spec in data["variables"].items():
        sheet.variables.append([name, *map(str, spec), *(["", ""] if len(spec) == 1 else [])])
    if sheet.kind == "fit":
        sheet.fields = {key: _join(data.get(key, [])) for key in ("x", "y", "weights")}
        sheet.fields["formula"] = data["formula"]
    else:
        sheet.fields = {"direction": data["direction"], "objective": data["objective"]}
        sheet.constraints = [
            [expr, sign, str(rhs)] for expr, sign, rhs in data.get("constraints", [])
        ]
    return sheet
