"""Translate one engineering description into a validated state-space experiment."""

from __future__ import annotations

from collections.abc import Callable

from mathagent.ai.contracts import FinishReason, LLMRequest, Message, ToolSpec
from mathagent.ai.errors import LLMError
from mathagent.core.contracts import JsonObject, new_id
from mathagent.core.dynamic_types import DynamicModel
from mathagent.services.api import KeyringStore, build_client
from mathagent.services.modeling import _read_action

_ACTION = "make_dynamic_model"
_NUMBER = {"type": "number"}
_VECTOR = {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 8}
_FIELDS: dict[str, object] = {
    "a": {"type": "array", "items": _VECTOR, "minItems": 1, "maxItems": 8},
    "b": _VECTOR,
    "c": _VECTOR,
    "x0": _VECTOR,
    "output_bias": _NUMBER,
    "target": _NUMBER,
    "dt": {"type": "number", "exclusiveMinimum": 0},
    "steps": {"type": "integer", "minimum": 2, "maximum": 20000},
    "limits": {"type": "array", "items": _NUMBER, "minItems": 2, "maxItems": 2},
    "mode": {"type": "string", "enum": ["step", "pid", "lqr", "train"]},
    "parameters": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 9},
}
_MODEL_SCHEMA = {
    "type": "object",
    "properties": _FIELDS,
    "required": list(_FIELDS),
    "additionalProperties": False,
}
_REASON = {
    "type": "object",
    "properties": {"reason": {"type": "string", "minLength": 1, "maxLength": 500}},
    "required": ["reason"],
    "additionalProperties": False,
}
_TOOLS = (
    ToolSpec(_ACTION, "建立连续单输入单输出线性状态空间模型及采样控制实验。", _MODEL_SCHEMA),
    ToolSpec("request_details", "指出完成建模还需用户提供的参数或约定。", _REASON),
    ToolSpec("decline_model", "说明哪些建模要求超出本入口的能力范围。", _REASON),
)
_SYSTEM = (
    "只调用一个已注册动作。把用户描述翻译为 dx/dt=A*x+B*u, y=C*x+output_bias，"
    "同一状态顺序用于 A、B、C 和初态 x0。单输入单输出，1 至 8 个状态，无直接通路或纯滞后。"
    "dt 以秒为单位，steps 是仿真时长除以 dt 的整数；limits 是实际控制输入的上下限。"
    "step 是恒定开环输入，parameters=[幅值]；pid 是并联式采样控制，parameters=[Kp,Ki,Kd]；"
    "lqr 使用全状态反馈，parameters=[每个状态的非负 Q 对角权重，正 R 权重]；"
    "train 训练线性状态反馈策略，并在独立初始状态工况评估，参数依次为正的初态扰动幅度、"
    "控制惩罚、反馈增益界，最多 4 个状态、600 步。目标为常值。"
    "只使用原句给出的或可唯一推导的参数，保持量纲一致。缺数据用 request_details；"
    "无法表达的目标用 decline_model。不要返回程序、界面、样式、仿真结果或训练结论。"
)


def propose_dynamic(
    sentence: str,
    *,
    should_stop: Callable[[], bool],
    protocol: str = "openai",
    model: str | None = None,
) -> tuple[DynamicModel, JsonObject]:
    """Build a model and its provenance using the user's configured provider."""
    sentence = sentence.strip()
    if not 1 <= len(sentence) <= 8000:
        raise ValueError("请输入 1 到 8000 字的动态建模问题")
    if should_stop():
        raise ValueError("已取消建模")
    try:
        client = build_client(protocol, model, store=KeyringStore())
        request = LLMRequest(
            messages=(Message("user", sentence),),
            system=_SYSTEM,
            tools=_TOOLS,
            model=client.profile.default_model,
        )
        response = client.complete(request, should_stop=should_stop)
    except LLMError as exc:
        raise ValueError(exc.user_message) from exc
    if should_stop():
        raise ValueError("已取消建模")
    if response.finish_reason != FinishReason.TOOL_CALLS or len(response.tool_calls) != 1:
        raise ValueError("建模服务须完整返回一个工具动作，请补充描述或重试")
    call = response.tool_calls[0]
    name = call.get("name")
    if name not in (_ACTION, "request_details", "decline_model"):
        raise ValueError("动态模型服务返回了未注册的动作")
    action = _read_action(call.get("arguments"))
    if name != _ACTION:
        if not isinstance(action, dict) or set(action) != {"reason"}:
            raise ValueError("缺少补充说明或拒答原因")
        reason = action["reason"]
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ValueError("建模服务须用简短文本说明原因")
        prefix = "需要补充信息" if name == "request_details" else "超出建模范围"
        raise ValueError(f"{prefix}：{reason.strip()}")
    experiment = DynamicModel.parse(action)
    return experiment, {
        "revision_id": new_id("rev"),
        "parent_revision_id": None,
        "source": "natural_language",
        "sentence": sentence,
        "provider": response.provider,
        "model": response.model,
        "action_name": _ACTION,
        "action": experiment.document(),
    }
