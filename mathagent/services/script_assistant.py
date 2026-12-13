"""Text-only proposal contract for providers without verified native tool support."""

from __future__ import annotations

import json
from collections.abc import Callable

from mathagent.ai.contracts import FinishReason, LLMRequest, Message
from mathagent.ai.errors import LLMError
from mathagent.core.contracts import JsonObject, new_id
from mathagent.services.model_script import EXAMPLES, GUIDE, ScriptModel, parse_script
from mathagent.services.modeling import _read_action
from mathagent.services.providers import Connection, provider_client

_SYSTEM = (
    "你是建模助手。严格输出一个 JSON 对象，唯一字段为 model（完整 TOML 字符串）"
    "或 question（缺少的条件或超出范围的原因）。不输出代码块、结果或可执行程序。"
    "识别用户的数学问题，保持量纲、整数性与全部约束。不得捏造缺失条件。"
    "若给定当前模型，请按要求修改并保留其余数据。用中文注释说明变量和目标。"
    "以下示例仅展示格式，不能把示例数值带入用户的问题。\n"
    + GUIDE
    + "\n\n"
    + "\n\n".join(EXAMPLES.values())
)


def generate_script(
    connection: Connection, sentence: str, context: str, stop: Callable[[], bool]
) -> tuple[ScriptModel, JsonObject]:
    if not 1 <= len(sentence.strip()) <= 8000:
        raise ValueError("请输入 1 至 8000 字的建模要求")
    if len(context) > 32000:
        raise ValueError("当前模型超过 32000 字，请缩减样本或关闭附带模型")
    if stop():
        raise ValueError("已取消建模")
    try:
        client = provider_client(connection)
        request = LLMRequest(
            messages=(
                Message(
                    "user", json.dumps({"要求": sentence, "当前模型": context}, ensure_ascii=False)
                ),
            ),
            model=client.profile.default_model,
            system=_SYSTEM,
            max_tokens=int(client.profile.defaults.get("max_tokens", 8192))
            if client.profile.models
            else 8192,
        )
        response = client.complete(request, should_stop=stop)
    except LLMError as error:
        raise ValueError(error.user_message) from error
    if stop() or response.finish_reason != FinishReason.STOP or response.tool_calls:
        raise ValueError("回复中断，请简化问题或检查模型配置后重试")
    action = _read_action(response.text)
    if isinstance(action, dict):
        question = action.get("question")
        if len(action) == 1 and isinstance(question, str) and question.strip():
            raise ValueError("请补充或调整条件 · " + question.strip()[:500])
        source = action.get("model")
        if len(action) == 1 and isinstance(source, str):
            return parse_script(source), {
                "source": "natural_language",
                "sentence": sentence,
                "provider": response.provider,
                "model": response.model,
                "revision_id": new_id("rev"),
            }
    raise ValueError("回复缺少有效的模型文档，请重新生成")
