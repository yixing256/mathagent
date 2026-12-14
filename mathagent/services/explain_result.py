"""services/explain_result.py — 把「选中的那次计算」变成请求，再把回答按 run_id 放回去。

D 的业务边界：拼一句中文摘要、带上 run_id、消费流、落一条记录。
不读表、不算数、不碰界面控件。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from ..ai.client import LLMClient
from ..ai.contracts import Capability, ChunkKind, FinishReason, LLMRequest, Message, Usage
from ..ai.errors import LLMError, LLMErrorCode
from ..ai.profiles import capabilities_for
from .assistant_progress import ThinkingPreview
from .solution_view import run_from_record

if TYPE_CHECKING:
    from .project_store import ProjectStore

DEFAULT_SYSTEM = (
    "你是数学建模助手的解释员。只根据用户给出的计算结果，用中文解释这个结果，"
    "不要重新计算，不要编造没有给出的数字。"
)


class RunView(Protocol):
    """A 的结果记录。D 只读这几样；实现成 dict 或对象都可以。"""

    run_id: str
    explanations: list[dict[str, Any]]


# E 的 SolveStatus 有六个词（mathagent/core/lp_types.py）；前四个是早期契约里的说法。
STATUS_TEXT = {
    "optimal": "求得最优解",
    "infeasible": "无可行解",
    "unbounded": "目标无界",
    "limit_reached": "在时间上限内没解完",
    "numerical_failure": "数值上算不下去",
    "invalid_input": "题目数据有问题",
    "error": "求解出错",
    "local_converged": "局部一阶收敛",
    "fitted": "已完成拟合",
    "simulated": "已完成仿真",
    "canceled": "计算已取消，没有求解结果",
    "failed": "后台计算失败，没有求解结果",
    "timed_out": "计算超时终止，没有求解结果",
}

_REQUIRED_FIELDS = ("run_id", "status")

_GOAL_FIELDS = ("objective_text", "goal", "objective")


def _has_goal(run: RunView | Mapping[str, Any]) -> bool:
    """目标描述三选一：objective_text / goal / 字符串型 objective（数字型是目标值，不算）。"""
    for name in _GOAL_FIELDS:
        text = _field(run, name)
        if isinstance(text, str) and text.strip():
            return True
    return False


def _clean_goal(text: str) -> str:
    """目标描述会被拼进「…目标是{它}，…」。用户写「让利润尽量大。」时别拼成「。，」。"""
    return text.strip().rstrip("。；，,;.").strip()


def _goal_text(run: RunView | Mapping[str, Any]) -> str:
    """`objective` 在两种数据里含义不同：契约里是目标那句话，E 的 Solution 里是目标值。"""
    for name in ("objective_text", "goal"):
        text = _field(run, name)
        if isinstance(text, str) and text.strip():
            return _clean_goal(text)
    value = _field(run, "objective")
    return value if isinstance(value, str) and value else "把这道题算清楚"


def _objective_value(run: RunView | Mapping[str, Any]) -> tuple[Any, str]:
    """目标值可能叫 objective_value（契约），也可能就是 objective（E 的 Solution）。"""
    value = _field(run, "objective_value")
    if value is None:
        raw = _field(run, "objective")
        value = None if isinstance(raw, str) else raw
    # 单位只认字符串：数字/None 混进来会拼成「目标值为 105。」
    unit = _field(run, "objective_unit", "")
    return value, unit.strip() if isinstance(unit, str) else ""


def _field(run: RunView | Mapping[str, Any], name: str, default: Any = None) -> Any:
    """B 传 dict 也行，A 传记录对象也行。"""
    if isinstance(run, Mapping):
        return run.get(name, default)
    return getattr(run, name, default)


def _unit(item: Mapping[str, Any]) -> str:
    unit = item.get("unit", "")
    return f" {unit}" if isinstance(unit, str) and unit.strip() else ""


def _num(value: Any) -> str:
    """2.0 打成 2；缺值、NaN、无穷都说人话——这些词原样进摘要，模型会照着念。"""
    if value is None:
        return "（没有数值）"
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e16:
        return str(int(value))
    if isinstance(value, float) and not math.isfinite(value):
        return "（没有数值）"
    return str(value)


def _variables_of(run: RunView | Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """E 的 Solution 给的是 values 字典（变量名 -> 数值），B 传的是列表，两种都收。"""
    variables = _field(run, "variables")
    # 只认列表：存坏的 JSON 里可能是数字/字符串，直接迭代会 TypeError，
    # 而这类数据不该让整个解释流程崩在界面上。
    if isinstance(variables, list | tuple) and variables:
        return [v for v in variables if isinstance(v, Mapping)]
    values = _field(run, "values")
    if isinstance(values, Mapping):
        units = _field(run, "units")
        units = units if isinstance(units, Mapping) else {}
        return [
            {"name": name, "value": value, "unit": units.get(name, "")}
            for name, value in values.items()
        ]
    return []


def _name(item: Mapping[str, Any]) -> str:
    """变量名缺失时给个中性称呼，不要在摘要里出现「?」。"""
    name = item.get("name")
    return name if isinstance(name, str) and name.strip() else "某个变量"


def _constraint_line(item: Mapping[str, Any]) -> str:
    """约束那一行也不许漏出「?」和「None」——摘要里的每个词模型都会照着念。"""
    text = item.get("text")
    text = text.strip() if isinstance(text, str) and text.strip() else "某个约束"
    slack = item.get("slack")
    if item.get("residual") is not None:
        return f"{text}（等式残差 {_num(item['residual'])}{_unit(item)}）"
    if slack is None:
        return f"{text}（剩余量没有给出）"
    return f"{text}（剩余 {_num(slack)}{_unit(item)}）"


def _listing(items: list[str], limit: int) -> str:
    """列表太长就只说前几项，剩下的用一句「等 N 项」带过——摘要不是台账。"""
    if len(items) <= limit:
        return "、".join(items)
    return "、".join(items[:limit]) + f" 等 {len(items)} 项"


def summary_line(run: RunView | Mapping[str, Any]) -> str:
    """把一次计算结果压成一句中文摘要，发给模型。

    数据不全时抛 INVALID_REQUEST，由调用方转成界面能显示的一句话。
    """
    missing = [name for name in _REQUIRED_FIELDS if not _field(run, name)]
    if not _has_goal(run):
        missing.append("objective_text")
    if missing:
        raise LLMError(
            LLMErrorCode.INVALID_REQUEST,
            f"missing run fields: {', '.join(missing)}",
            user_message="这条结果的数据不完整，无法解释",
        )
    status = str(_field(run, "status"))
    outcome_text = STATUS_TEXT.get(status) or f"求解状态是 {status}（这个状态 D 还不认识）"
    if status == "limit_reached" and _field(run, "has_incumbent"):
        outcome_text = "已达限，有经验证的可行方案，最优性尚未证明"
    pieces = [f"这次计算的目标是{_goal_text(run)}，{outcome_text}。"]
    variables = _variables_of(run)
    if variables:
        items = [f"{_name(v)} {_num(v.get('value'))}{_unit(v)}" for v in variables]
        if items:
            pieces.append("各项取值为：" + _listing(items, 8) + "。")
    value, unit = _objective_value(run)
    if value is not None:
        pieces.append(f"目标值为 {_num(value)}{unit}。")
    raw_constraints = _field(run, "constraints")
    constraints = raw_constraints if isinstance(raw_constraints, list | tuple) else []
    limits = [_constraint_line(c) for c in constraints if isinstance(c, Mapping)]
    if limits:
        pieces.append("约束情况：" + _listing(limits, 6) + "。")
    details = _field(run, "details")
    if isinstance(details, list) and details:
        pieces.append("；".join(str(detail) for detail in details) + "。")
    return "".join(pieces)


def _append_record(run: RunView | MutableMapping[str, Any], record: dict[str, Any]) -> None:
    """往结果记录上挂一条解释；`explanations` 不是列表（null、字符串、旧数据）也不能崩。

    A 把工程存成 JSON 再读回来时，`explanations` 可能是 `null`；这里就地改成列表，
    否则一次正常解释会以 AttributeError 收场，界面看到的是「内部错误」。
    """
    if isinstance(run, MutableMapping):
        existing = run.get("explanations")
        if not isinstance(existing, list):
            existing = []
            run["explanations"] = existing
        existing.append(record)
        return
    existing = getattr(run, "explanations", None)
    try:
        if not isinstance(existing, list):
            run.explanations = []
        run.explanations.append(record)
    except (AttributeError, TypeError):
        # 只读/冻结的记录（比如 frozen dataclass）挂不上去：不能因此让
        # 一次已经成功的解释变成「内部错误」。记录本身仍在 outcome.record 里。
        return


@dataclass
class ExplainOutcome:
    status: str  # 契约只有三种：ok | error | canceled
    text: str = ""
    user_message: str = ""
    code: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    record: dict[str, Any] | None = None
    # 服务说了「X 秒后再试」时带上，界面可以显示倒计时，而不是干说「请稍后」。
    retry_after: float | None = None


class ExplainService:
    def __init__(self, client: LLMClient, system: str = DEFAULT_SYSTEM):
        self.client = client
        self.system = system

    def settings_state(self) -> tuple[str, str]:
        """给设置页用的两种状态：未配置 / 可回答。

        缺地址、缺密钥、缺模型都算「未配置」——只有前两项齐了却报「可以回答」，
        用户点下去会立刻吃一个 invalid_request，比直接说没配好更难懂。
        不能流式回答的模型也归到「未配置」：D 只有流式这一条通道（complete() 就是
        循环读 stream()），这类模型点了也没有结果，不如当场说清楚。
        """
        try:
            self.client.resolve()
        except LLMError as exc:
            return "not_configured", exc.user_message
        model = self.client.profile.default_model.strip()
        if not model:
            return "not_configured", "还没有选择模型，请在设置里填写。"
        caps = capabilities_for(self.client.profile, model)
        if not caps.supports("stream"):
            if caps.of("stream") is Capability.UNKNOWN:
                return (
                    "not_configured",
                    "还没有验证过这个模型能不能流式回答，请换一个已经验证过的模型。",
                )
            return (
                "not_configured",
                "这个模型不支持流式回答，没法用它解释结果，请换一个模型。",
            )
        return "ready", "可以回答。"

    def build_request(
        self,
        run: RunView | Mapping[str, Any],
        prompt_version: str = "v1",
        max_tokens: int | None = 600,
        temperature: float | None = 0.2,
    ) -> LLMRequest:
        sent_text = summary_line(run)
        if not sent_text.strip():
            raise LLMError(
                LLMErrorCode.INVALID_REQUEST,
                "empty summary",
                user_message="这次计算结果没有可解释的内容。",
            )
        return LLMRequest(
            messages=(Message(role="user", text=sent_text),),
            system=self.system,
            max_tokens=max_tokens,
            temperature=temperature,
            model=self.client.profile.default_model,
            stream=True,
            metadata={"run_id": str(_field(run, "run_id", "")), "prompt_version": prompt_version},
        )

    def explain(
        self,
        run: RunView | MutableMapping[str, Any],
        request: LLMRequest | None = None,
        should_stop: Callable[[], bool] | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_thinking: Callable[[str], None] | None = None,
    ) -> ExplainOutcome:
        try:
            req = request or self.build_request(run)
            if not req.run_id or req.run_id != str(_field(run, "run_id", "")):
                raise LLMError(
                    LLMErrorCode.INVALID_REQUEST,
                    "preview run_id differs from selected run",
                    user_message="已预览的内容属于另一次计算，请重新预览当前结果。",
                )
        except LLMError as exc:
            # 连请求都拼不出来（比如结果是空的）：给界面一个可显示的结论，不留记录。
            return ExplainOutcome("error", "", exc.user_message, exc.code.value, {}, None, None)
        parts: list[str] = []
        usage = Usage()
        finish: FinishReason | None = None
        preview = ThinkingPreview(on_thinking)
        try:
            for chunk in self.client.stream(req, should_stop):
                if chunk.kind is ChunkKind.TEXT_DELTA:
                    parts.append(chunk.text)
                    if on_delta is not None:
                        on_delta(chunk.text)
                elif chunk.kind is ChunkKind.THINKING_DELTA:
                    preview.push(chunk.text)
                elif chunk.kind is ChunkKind.USAGE and chunk.usage is not None:
                    usage = usage.merged(chunk.usage)
                elif chunk.kind is ChunkKind.DONE and chunk.finish_reason is not None:
                    finish = chunk.finish_reason
        except LLMError as exc:
            text = "".join(parts)
            # 契约定死三种 status：取消就是 canceled（不是 cancelled），
            # 收到半句后出错仍然算 error——文字留在 outcome.text 里给界面保留。
            status = "canceled" if exc.code is LLMErrorCode.CANCELED else "error"
            outcome = ExplainOutcome(
                status,
                text,
                exc.user_message,
                exc.code.value,
                _usage_dict(usage),
                None,
                exc.retry_after,
            )
            return self._persist(run, req, outcome)
        finally:
            preview.finish()

        text = "".join(parts)
        if text:
            outcome = ExplainOutcome("ok", text, "", "", _usage_dict(usage))
        else:
            # 空正文有它自己的原因，分开说话才有用：推理模型的思考过程也算在
            # max_tokens 里，预算给小了就会出现「一个字没吐、token 已经用完」。
            message, code = _empty_answer_hint(finish)
            outcome = ExplainOutcome("error", "", message, code, _usage_dict(usage))
        return self._persist(run, req, outcome)

    def explain_saved_run(
        self,
        store: ProjectStore,
        run_id: str,
        request: LLMRequest | None = None,
        should_stop: Callable[[], bool] | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_thinking: Callable[[str], None] | None = None,
    ) -> ExplainOutcome:
        """发送所选运行的摘要，把回复或中断记录追加到同一运行。

        预览时调用 build_request(run_from_record(store.load_run(run_id)))。
        工程读写失败时抛出存储异常，调用方据此提示用户保存失败。
        """
        view = run_from_record(store.load_run(run_id))
        outcome = self.explain(view, request, should_stop, on_delta, on_thinking)
        if outcome.record is not None:
            store.append_explanation(run_id, outcome.record)
        return outcome

    def _persist(
        self, run: RunView | MutableMapping[str, Any], req: LLMRequest, outcome: ExplainOutcome
    ) -> ExplainOutcome:
        """失败也留一条记录：出问题的那次同样要能追到 run_id 与发出的话。"""
        outcome.record = self._record(req, outcome)
        _append_record(run, outcome.record)
        return outcome

    def _record(self, req: LLMRequest, outcome: ExplainOutcome) -> dict[str, Any]:
        return {
            "run_id": req.run_id,
            "model": req.model,
            "endpoint": self.client.profile.name,
            "prompt_version": str(req.metadata.get("prompt_version", "")),
            "sent_text": req.messages[0].text if req.messages else "",
            "status": outcome.status,
            "text": outcome.text,
            "error": outcome.user_message,
            "code": outcome.code,
            "usage": outcome.usage,
        }


def _usage_dict(usage: Usage) -> dict[str, Any]:
    if usage.input_tokens is None and usage.output_tokens is None:
        return {}
    return {
        "input": usage.input_tokens,
        "output": usage.output_tokens,
        "total": usage.total_tokens,
    }


def _empty_answer_hint(finish: FinishReason | None) -> tuple[str, str]:
    """正文一个字都没有时，把原因说到点子上。"""
    if finish is FinishReason.LENGTH:
        return (
            "回答被长度上限截断了，正文一个字都没留下——推理模型的思考过程也占用这个额度。"
            "重试一次，或把回答长度上限调大（比如 600 调到 1200）。",
            "empty_answer",
        )
    if finish is FinishReason.CONTENT_FILTER:
        return ("服务把这次回答拦下来了（内容过滤），换个问法再试。", "content_filter")
    return ("服务返回了空回答，重试一次通常就好；连续出现两次请换一个模型试试。", "empty_answer")
