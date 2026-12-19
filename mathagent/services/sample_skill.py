"""Turn locally pasted spreadsheet columns into an editable fit, without a network call."""

from __future__ import annotations

import re
from collections.abc import Callable

from mathagent.core.contracts import JsonObject
from mathagent.core.dynamic_types import number
from mathagent.services.model_templates.blueprint import new_blueprint

CURVES = {
    "直线": "直线",
    "线性": "直线",
    "二次": "二次多项式",
    "二次曲线": "二次多项式",
    "二次多项式": "二次多项式",
}
EXAMPLE = {
    "直线": "0, 1.1\n1, 3\n2, 4.9\n3, 7.2\n4, 8.9",
    "二次多项式": "0, 1.1\n1, 2.9\n2, 7\n3, 13.1\n4, 20.9",
}
SAMPLE_TOOL: JsonObject = {
    "name": "fit_samples",
    "description": "两列数据拟合。samples 每行两个数字 x,y。省略时使用合成示例。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "curve": {"type": "string", "enum": ["直线", "二次多项式"]},
            "samples": {"type": "string", "minLength": 1, "maxLength": 500000},
        },
        "required": ["curve"],
        "additionalProperties": False,
    },
}


def sample_request(text: str) -> JsonObject | None:
    header, _, data = text.strip().partition("\n")
    matched = re.fullmatch(
        r"(?:请|我|想|要|帮|做|一个|建|创建|用|对|数据|进行|一下|生成|给|建模|，|、|\s)*"
        r"(直线|线性|二次(?:曲线|多项式)?)拟合(?:模型|一下|数据|示例|。|：|:|\s)*",
        header,
    )
    if not matched:
        return None
    args: JsonObject = {"curve": CURVES[matched[1]]}
    if data.strip():
        args["samples"] = data
    return args


def build_fit(args: dict[str, object], stop: Callable[[], bool] | None = None) -> str:
    curve = args.get("curve")
    if set(args) - {"curve", "samples"} or not isinstance(curve, str) or curve not in EXAMPLE:
        raise ValueError("拟合类型请选择直线或二次多项式")
    pasted = args.get("samples", EXAMPLE[curve])
    if not isinstance(pasted, str) or len(pasted) > 500000 or not pasted.strip():
        raise ValueError("请粘贴两列非空数据，最多 50 万字符")
    x: list[float] = []
    y: list[float] = []
    for i, line in enumerate(pasted.splitlines(), 1):
        if stop and stop():
            raise ValueError("已取消拟合")
        if not line.strip():
            continue
        cells = re.split(r"[,，\t]", line) if re.search(r"[,，\t]", line) else line.split()
        if len(cells) != 2:
            raise ValueError(f"第 {i} 行需要两列，请检查分隔符或空单元格")
        if i == 1 and all(
            re.fullmatch(r"[^\W\d_]+", c.strip())
            and c.strip().lower() not in {"nan", "inf", "null", "na"}
            for c in cells
        ):
            continue
        try:
            a, b = (number(float(c), "样本") for c in cells)
        except ValueError as exc:
            raise ValueError(f"第 {i} 行需要两个有限数字，请检查空单元格和单位") from exc
        if len(x) >= 10000:
            raise ValueError("最多支持 10000 行样本")
        x.append(a)
        y.append(b)
    required = 2 if curve == "直线" else 3
    if len(set(x)) < required:
        raise ValueError(f"{curve}拟合至少需要 {required} 个不同的 x 值")
    sheet = new_blueprint("fit")
    sheet.set_curve(curve)
    sheet.fields.update(x=", ".join(map(str, x)), y=", ".join(map(str, y)))
    origin = "输入样本" if "samples" in args else "合成示例，非实测"
    sheet.comments.append(f"# {curve}拟合 · {origin} · {len(x)} 组")
    return sheet.source()
