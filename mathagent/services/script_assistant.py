"""Route a single proposal through registered skills or a validated text contract."""

from __future__ import annotations

import json
from collections.abc import Callable

from mathagent.ai.contracts import FinishReason, LLMRequest, Message
from mathagent.ai.errors import LLMError
from mathagent.ai.redact import redact
from mathagent.core.contracts import JsonObject, new_id
from mathagent.services.assistant_progress import ThinkingPreview
from mathagent.services.control_skills import SKILLS, match_control, operating_limit, parse_form
from mathagent.services.model_mcp import ModelTools
from mathagent.services.model_script import EXAMPLES, GUIDE, ScriptModel, parse_script
from mathagent.services.modeling import _read_action
from mathagent.services.providers import Connection, provider_client
from mathagent.services.sample_skill import sample_request

_SYSTEM = (
    "你是数学建模助手。优先交付可运行的草案，自行选择合适的公式、变量和方法。"
    "严格输出一个 JSON 对象，不输出代码块、求解结果或程序。可选三种格式：\n"
    '1. {"tool":"工具名","arguments":{}}，优先用下列本地技能，只传用户给出的数值，'
    "按字段单位换算，其余字段省略。仅当技能完整表达需求且没有当前文档时才可选。\n"
    '2. {"model":"完整 TOML 字符串","assumptions":"示例值、单位和适用范围"}。'
    "缺数据时主动选择明确标为示例的试算参数或合成样本，并在 TOML 注释注明。"
    "不得伪称实测。说明变量、方程及用途。无需假设时可省略 assumptions。"
    "保留用户给定数据、约束、整数性和量纲，若附带当前模型只改指定部分。\n"
    '3. {"question":"一个简短问题"}。仅用于用户禁止假设、无法判定目标、'
    "必须依赖真实数据或超出范围时。一次只追问最重要的一项，并给建议或选项。"
    "以下示例仅展示格式。\n" + GUIDE + "\n\n" + "\n\n".join(EXAMPLES.values())
)


def generate_script(
    connection: Connection,
    sentence: str,
    context: str,
    stop: Callable[[], bool],
    *,
    previous: str = "",
    supplied: JsonObject | None = None,
    from_form: bool = False,
    samples: JsonObject | None = None,
    progress: Callable[[str], None] | None = None,
    thinking: Callable[[str], None] | None = None,
) -> tuple[ScriptModel, JsonObject]:
    if not 1 <= len(sentence.strip()) <= 8000:
        raise ValueError("请输入 1 至 8000 字的建模要求")
    if len(context) > 32000:
        raise ValueError("当前模型超过 32000 字，请缩减样本或关闭附带模型")

    def step(label: str) -> None:
        if stop():
            raise ValueError("已取消建模")
        if progress:
            progress(label)

    step("检查输入和可用技能")
    tools = ModelTools(stop)
    snapshot: JsonObject = {
        "source": "natural_language",
        "sentence": sentence,
        "revision_id": new_id("rev"),
    }

    def use_tool(name: str, values: JsonObject) -> tuple[ScriptModel, JsonObject]:
        if name == "fit_samples":
            step("调用本机 MCP · 核对两列样本")
            source = tools.call(name, values)
            step("检查拟合公式和参数")
            draft = parse_script(source)
            snapshot.update(
                {
                    "skill": name,
                    "curve": values["curve"],
                    "provider": snapshot.get("provider", "local"),
                }
            )
            if "samples" not in values:
                snapshot["assumptions"] = "合成样本，仅用于演示。可粘贴两列实测数据重新拟合。"
            return draft, snapshot
        if name not in SKILLS:
            raise ValueError("未注册的建模技能，请重新描述需求")
        skill = SKILLS[name]
        step("调用本机 MCP · " + skill.title)
        source = tools.call(name, values)
        step("检查状态方程、控制参数和采样步数")
        draft = parse_script(source)
        warning = operating_limit(skill, values)
        if warning:
            snapshot["operating_limit"] = warning
        snapshot.update(
            {"skill": name, "specified": values, "provider": snapshot.get("provider", "local")}
        )
        return draft, snapshot

    if from_form:
        return use_tool(previous, parse_form(previous, supplied or {}))
    fit = samples if samples is not None else sample_request(sentence) if not context else None
    if fit is not None:
        return use_tool("fit_samples", fit)
    match = match_control(sentence, previous) if not context else None
    if match:
        skill, overrides = match
        values: JsonObject = dict(supplied or {}) if previous == skill.name else {}
        values.update(overrides)
        return use_tool(skill.name, values)
    step("请求 " + (connection.model or connection.label) + " 选择技能或编写模型")
    preview = ThinkingPreview(thinking)
    try:
        client = provider_client(connection)
        request = LLMRequest(
            messages=(
                Message(
                    "user", json.dumps({"要求": sentence, "当前模型": context}, ensure_ascii=False)
                ),
            ),
            model=client.profile.default_model,
            system=_SYSTEM
            + "\n本机技能（用 JSON 指定，不调用协议函数）：\n"
            + json.dumps(tools.tools, ensure_ascii=False),
            prefer_thinking=thinking is not None,
            max_tokens=int(client.profile.defaults.get("max_tokens", 8192))
            if client.profile.models
            else 8192,
        )
        response = client.complete(request, should_stop=stop, on_thinking=preview.push)
    except LLMError as error:
        raise ValueError(error.user_message) from error
    finally:
        preview.finish()
    step("核对模型回复")
    if response.finish_reason == FinishReason.LENGTH:
        raise ValueError("思考与正文合计超过输出上限，请缩短描述或减少附带数据")
    if response.finish_reason != FinishReason.STOP or response.tool_calls:
        raise ValueError("回复中断，请简化问题或检查模型配置后重试")
    action = _read_action(response.text)
    snapshot.update({"provider": response.provider, "model": response.model})
    if isinstance(action, dict):
        question = action.get("question")
        if len(action) == 1 and isinstance(question, str) and question.strip():
            raise ValueError("请补充或调整条件 · " + redact(question.strip())[:500])
        if not context and set(action) == {"tool", "arguments"}:
            name, args = action["tool"], action["arguments"]
            if isinstance(name, str) and isinstance(args, dict):
                return use_tool(name, args)
        source = action.get("model")
        assumptions = action.get("assumptions", "")
        if (
            action.keys() <= {"model", "assumptions"}
            and isinstance(source, str)
            and isinstance(assumptions, str)
        ):
            step("检查文档字段和数学表达式")
            if assumptions.strip():
                summary = redact(" ".join(assumptions.split()))[:500]
                snapshot["assumptions"] = summary
                source = "# 试算假设 · " + summary + "\n" + source
            return parse_script(source), snapshot
    raise ValueError("回复缺少有效的模型文档，请重新生成")
