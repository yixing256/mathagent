"""Small, auditable PID experiments. SI plant states, explicit display units."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass

from mathagent.core.contracts import JsonObject
from mathagent.core.dynamic_types import DynamicModel, number


@dataclass(frozen=True)
class Field:
    label: str
    default: float
    minimum: float = 0
    maximum: float = 1e6


@dataclass(frozen=True)
class Skill:
    name: str
    title: str
    subjects: str
    unit: str
    equation: str
    fields: dict[str, Field]


def _pid(kp: float, ki: float, kd: float) -> dict[str, Field]:
    return {"kp": Field("比例 Kp", kp), "ki": Field("积分 Ki", ki), "kd": Field("微分 Kd", kd)}


MOTOR = Skill(
    "motor_pid",
    "直流电机调速",
    r"电机|马达|motor",
    "rpm",
    "L·di/dt = u − R·i − Ke·ω\nJ·dω/dt = Kt·i − b·ω\nn = 30·ω/π（rpm），空载、静止启动",
    {
        "target": Field("目标转速 (rpm)", 1500),
        "voltage": Field("电压上限 (V)", 12, 0.01, 1000),
        **_pid(0.012, 0.09, 0.00005),
        "r": Field("电阻 R (Ω)", 2, 1e-6),
        "l": Field("电感 L (H)", 0.005, 1e-8),
        "j": Field("转动惯量 J (kg·m²)", 0.0002, 1e-10),
        "b": Field("阻尼 b (N·m·s/rad)", 0.0002),
        "ke": Field("反电势 Ke (V·s/rad)", 0.05, 1e-8),
        "kt": Field("转矩 Kt (N·m/A)", 0.05, 1e-8),
        "dt": Field("采样周期 (s)", 0.001, 1e-6, 1),
        "duration": Field("时长 (s)", 2, 1e-5),
    },
)
HEAT = Skill(
    "thermal_pid",
    "温度控制",
    r"温度|温控|加热|恒温",
    "°C",
    "τ·dT/dt = Ta − T + K·u，初温为环境温度，u 为加热功率百分比",
    {
        "target": Field("目标温度 (°C)", 60, -273.15),
        "ambient": Field("环境温度 (°C)", 20, -273.15),
        **_pid(2.4, 0.08, 0.1),
        "tau": Field("时间常数 (s)", 30, 1e-6),
        "gain": Field("热增益 (°C/%)", 0.8, 1e-6),
        "dt": Field("采样周期 (s)", 0.2, 1e-6),
        "duration": Field("时长 (s)", 180, 1e-5),
    },
)
TANK = Skill(
    "tank_pid",
    "水箱液位控制",
    r"水箱|液位|水位",
    "m",
    "A·dh/dt = u − k·h，线性排水，初始空箱，u 为进水流量 (m³/s)",
    {
        "target": Field("目标液位 (m)", 1.2),
        "flow": Field("最大进水 (m³/s)", 0.08, 1e-8),
        **_pid(0.12, 0.005, 0.01),
        "area": Field("截面积 A (m²)", 1, 1e-6),
        "drain": Field("排水系数 k (m²/s)", 0.04, 1e-8),
        "dt": Field("采样周期 (s)", 0.1, 1e-6),
        "duration": Field("时长 (s)", 150, 1e-5),
    },
)
SKILLS = {s.name: s for s in (MOTOR, HEAT, TANK)}


def operating_limit(skill: Skill, fields: JsonObject) -> str:
    """DC equilibrium under constant bounded input, independent of PID tuning."""
    v = {k: number(fields.get(k, f.default), f.label) for k, f in skill.fields.items()}
    low = 0.0
    if skill is MOTOR:
        high = v["voltage"] / (v["ke"] + v["r"] * v["b"] / v["kt"]) * 30 / math.pi
    elif skill is HEAT:
        low = v["ambient"]
        high = low + 100 * v["gain"]
    else:
        high = v["flow"] / v["drain"]
    if low <= v["target"] <= high:
        return ""
    return f"目标超出稳态范围 {low:.5g} 至 {high:.5g} {skill.unit}。请核对目标和对象参数。"


def build_control(skill: Skill, supplied: dict[str, object]) -> str:
    if set(supplied) - skill.fields.keys():
        raise ValueError("包含无法识别的参数，请按参数表填写")
    v = {}
    notes = [
        skill.title + " PID · 生成时的仿真假设，未经实机验证",
        skill.equation,
        "e = 目标 − 输出，u = Kp·e + Ki·∫e dt − Kd·dy/dt，限幅并抑制积分饱和",
    ]
    for key, field in skill.fields.items():
        value = number(supplied.get(key, field.default), field.label)
        if not field.minimum <= value <= field.maximum:
            raise ValueError(f"{field.label} 应在 {field.minimum:g} 至 {field.maximum:g} 之间")
        v[key] = value
        origin = "指定" if key in supplied else "示例"
        notes.append(f"{field.label} = {value} · {origin}")
    steps = v["duration"] / v["dt"]
    if not math.isclose(steps, round(steps), rel_tol=1e-10) or not 2 <= round(steps) <= 20000:
        raise ValueError("仿真时长须为采样周期的整数倍，且为 2 至 20000 步")
    bias = 0.0
    if skill is MOTOR:
        l_ind, j = v["l"], v["j"]
        a = [[-v["r"] / l_ind, -v["ke"] / l_ind], [v["kt"] / j, -v["b"] / j]]
        b, c, limit = [1 / l_ind, 0.0], [0.0, 30 / math.pi], v["voltage"]
    elif skill is HEAT:
        bias = v["ambient"]
        a, b, c, limit = [[-1 / v["tau"]]], [v["gain"] / v["tau"]], [1.0], 100.0
    else:
        a, b, c, limit = [[-v["drain"] / v["area"]]], [1 / v["area"]], [1.0], v["flow"]
    model = DynamicModel.parse(
        dict(
            a=a,
            b=b,
            c=c,
            x0=[0.0] * len(a),
            output_bias=bias,
            target=v["target"],
            dt=v["dt"],
            steps=round(steps),
            limits=[0.0, limit],
            mode="pid",
            parameters=[v["kp"], v["ki"], v["kd"]],
        )
    )
    lines = ["# " + line for note in notes for line in note.splitlines()]
    lines.append('kind = "dynamic"')
    lines.extend(f"{k} = {json.dumps(val)}" for k, val in model.document().items())
    return "\n".join(lines)


# Consume the whole short request. Never erase unknown constraints or units.
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?"
_LINK = r"(?:设置为|设为|改为|改成|调到|调为|为|是|到|=|:|：)?"
_NOISE = re.compile(
    r"没有数据|没数据|没有参数|没有公式|默认值?|先|请|麻烦|帮|给|我|想|要|需要|做|搭建|建立|"
    r"创建|生成|建模|建|设计|一个|一套|个|的|闭环|控制器?|调节|"
    r"模型|系统|仿真|模拟|运行|试试|示例|参数|用|设置|把|将|并|和|[，,。；;！!、]"
)

_TIME = {"s": 1.0, "秒": 1.0, "ms": 0.001, "毫秒": 0.001, "min": 60.0, "分钟": 60.0}
_UNITS = {
    "dt": _TIME,
    "duration": _TIME,
    "tau": _TIME,
    "voltage": {"v": 1.0, "伏": 1.0, "伏特": 1.0, "mv": 0.001},
    "r": {"ω": 1.0, "欧姆": 1.0, "欧": 1.0, "ohm": 1.0},
    "l": {"h": 1.0, "亨": 1.0, "mh": 0.001, "毫亨": 0.001, "μh": 1e-6, "uh": 1e-6},
    "rpm": {
        "rpm": 1.0,
        "转/分": 1.0,
        "转/分钟": 1.0,
        "转": 1.0,
        "r/min": 1.0,
        "rad/s": 30 / math.pi,
    },
    "ambient": {"°c": 1.0, "℃": 1.0, "度": 1.0},
    "m": {"m": 1.0, "米": 1.0, "cm": 0.01, "厘米": 0.01, "mm": 0.001, "毫米": 0.001},
    "flow": {"m³/s": 1.0, "m3/s": 1.0, "l/s": 0.001, "升/秒": 0.001},
    "area": {"m²": 1.0, "m2": 1.0, "平方米": 1.0},
    "j": {"kg·m²": 1.0, "kg*m2": 1.0},
    "b": {"n·m·s/rad": 1.0},
    "ke": {"v·s/rad": 1.0},
    "kt": {"n·m/a": 1.0},
    "drain": {"m²/s": 1.0},
    "gain": {"°c/%": 1.0},
}


def parse_form(name: str, fields: JsonObject) -> JsonObject:
    skill = SKILLS.get(name)
    if not skill or fields.keys() - skill.fields.keys():
        raise ValueError("参数表与当前模型不一致，请重新打开")
    result: JsonObject = {}
    for key, raw in fields.items():
        spec = skill.fields[key]
        unit_key = ("ambient" if skill is HEAT else skill.unit) if key == "target" else key
        text = str(raw).strip().lower()
        match = re.fullmatch("(" + _NUMBER + r")\s*(.*)", text)
        units = _UNITS.get(unit_key, {})
        if not match or (match[2] and match[2] not in units):
            raise ValueError(f"{spec.label} 请填写数字或使用标注单位")
        result[key] = float(match[1]) * units.get(match[2], 1.0)
    return result


def match_control(text: str, previous: str = "") -> tuple[Skill, dict[str, float]] | None:
    """Recognize only simple SISO requests. Richer descriptions go to the provider."""
    raw = re.sub(r"\s+", "", text.lower())
    if len(raw) > 512:
        return None
    matches = [s for s in SKILLS.values() if re.search(s.subjects, raw)]
    if len(matches) > 1:
        return None
    skill = matches[0] if matches else SKILLS.get(previous)
    if skill is None or ("pid" not in raw and skill.name != previous):
        return None
    values: dict[str, float] = {}
    units = {
        "motor_pid": "rpm|r/min|转/分(?:钟)?|转每分(?:钟)?|转",
        "thermal_pid": "℃|°c|度",
        "tank_pid": "米|m",
    }
    target_unit = units[skill.name]

    def extract(key: str, names: str, unit: str = "", scale: float = 1.0) -> None:
        nonlocal raw

        def consume(m: re.Match[str]) -> str:
            if key in values:
                raise ValueError(f"{skill.fields[key].label} 重复，请只保留一个值")
            values[key] = float(m[1]) * scale
            return " "

        raw = re.sub(names + _LINK + "(" + _NUMBER + ")" + unit, consume, raw)

    for key in ("kp", "ki", "kd", "ke", "kt"):
        if key in skill.fields:
            extract(key, key)
    if skill is MOTOR:
        extract("voltage", r"(?:电源电压|电压上限|电压|供电)?", r"(?:v|伏特|伏)")
        extract("voltage", r"(?:电源电压|电压上限|电压|供电)")
        extract("r", "(?:电阻|r)", r"(?:ω|欧姆|欧)?")
        extract("l", "(?:电感|l)", r"(?:mh|毫亨)", 0.001)
        extract("l", "(?:电感|l)", r"(?:h|亨)?")
        extract("j", "(?:转动惯量|j)")
        extract("b", "(?:阻尼|b)")
        extract("target", r"(?:目标转速|转速|目标)?", "rad/s", 30 / math.pi)
    if skill is TANK:
        extract("target", r"(?:目标液位|液位|目标)?", "(?:cm|厘米)", 0.01)
        extract("area", r"(?:截面积|面积)", r"(?:m²|m2|平方米)")
        extract("flow", r"(?:最大进水|流量)", r"(?:l/s|升/秒)", 0.001)
    if skill is HEAT:
        extract("ambient", "环境温度", r"(?:℃|°c|度)?")
        extract("tau", "时间常数", r"(?:秒|s)?")
    extract("dt", "(?:采样周期|dt)", r"(?:ms|毫秒)", 0.001)
    extract("dt", "(?:采样周期|dt)", r"(?:秒|s)?")
    extract("duration", "(?:仿真时长|时长|仿真)", r"(?:秒|s)")
    name = {"motor_pid": "转速", "thermal_pid": "温度", "tank_pid": "液位"}[skill.name]
    extract("target", rf"(?:目标{name}|{name}|目标|target)", rf"(?:{target_unit})?")
    extract("target", "", rf"(?:{target_unit})")
    bare = re.fullmatch(_LINK + "(" + _NUMBER + ")", raw)
    if previous == skill.name and bare:
        values["target"] = float(bare[1])
        raw = ""
    if not values and "pid" not in raw:
        return None
    raw = re.sub(skill.subjects + "|pid", "", raw)
    if skill is MOTOR:
        raw = re.sub("直流|调速|转速|速度|转动|dc", "", raw)
    return (skill, values) if not _NOISE.sub("", raw).strip() else None
