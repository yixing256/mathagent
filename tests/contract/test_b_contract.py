"""D ↔ B 的契约冻结点：两态文案、错误文案表、缺字段的宽容处理。

这些字符串会被 B 原样显示在界面上，所以一旦改动就是两边一起改。
见 docs/d-b-contract.md。
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pytest
from mathagent.ai.capability import Capabilities
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import Capability, LLMRequest, Message
from mathagent.ai.errors import _USER_MESSAGES, LLMError, LLMErrorCode
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.services.explain_result import ExplainService, summary_line
from mathagent.services.solution_view import run_from_solution

from .helpers import FAKE_ENV, FAKE_KEY, transport_returning

NOT_CONFIGURED_URL = "还没有填写服务地址，请在设置里填写。"
NOT_CONFIGURED_KEY = "还没有配置密钥，请在设置里填写。"
NOT_CONFIGURED_STREAM = "这个模型不支持流式回答，没法用它解释结果，请换一个模型。"
NOT_CONFIRMED_STREAM = "还没有验证过这个模型能不能流式回答，请换一个已经验证过的模型。"


def service(env: dict[str, str], profile=None) -> ExplainService:
    # 真实档位由设置页填过模型；这里补上，否则 settings_state 会（正确地）说没配好。
    real = profile or dataclasses.replace(OPENAI_COMPATIBLE, default_model="deepseek-flash")
    client = LLMClient(real, transport_returning(""), env)
    return ExplainService(client)


def test_missing_base_url_says_fill_in_address() -> None:
    status, hint = service({}).settings_state()
    assert (status, hint) == ("not_configured", NOT_CONFIGURED_URL)


def test_missing_key_says_fill_in_key() -> None:
    env = {"MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "https://example.invalid/v1"}
    status, hint = service(env).settings_state()
    assert (status, hint) == ("not_configured", NOT_CONFIGURED_KEY)


def test_configured_profile_is_ready() -> None:
    assert service(FAKE_ENV).settings_state() == ("ready", "可以回答。")


def _profile_with_stream(capability: Capability):
    caps = Capabilities({**dict(OPENAI_COMPATIBLE.capabilities), "stream": capability})
    return dataclasses.replace(
        OPENAI_COMPATIBLE,
        capabilities=caps,
        default_model="deepseek-flash",
        model_capabilities={},  # 不让实测表把 stream 改回支持
    )


def test_profile_without_stream_is_not_configured() -> None:
    """D 只有流式通道；不能流式的模型点了也拿不到结果，不能报「可以回答」。"""
    profile = _profile_with_stream(Capability.UNSUPPORTED)
    assert service(FAKE_ENV, profile).settings_state() == ("not_configured", NOT_CONFIGURED_STREAM)


def test_profile_with_unverified_stream_is_not_configured() -> None:
    """没实测过的模型默认保守：既然不能确认能流式，就别让用户点。"""
    profile = _profile_with_stream(Capability.UNKNOWN)
    assert service(FAKE_ENV, profile).settings_state() == ("not_configured", NOT_CONFIRMED_STREAM)


def test_model_missing_is_not_reported_as_ready() -> None:
    """只有地址和密钥、没填模型时不能说「可以回答」——点下去立刻就会失败。"""
    profile = dataclasses.replace(OPENAI_COMPATIBLE, default_model="")
    assert service(FAKE_ENV, profile).settings_state() == (
        "not_configured",
        "还没有选择模型，请在设置里填写。",
    )


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (LLMErrorCode.AUTH, "密钥不对或已经失效。请到设置里重新填一次。"),
        (LLMErrorCode.RATE_LIMIT, "服务有点忙，请求被限流了。等几秒再点一次。"),
        (
            LLMErrorCode.INVALID_REQUEST,
            "这个服务不接受当前的请求，多半是模型名写错或接口类型选错。请检查设置里的「模型」和「接口类型」。",
        ),
        (
            LLMErrorCode.CONTEXT_LENGTH,
            "要解释的内容太长，超过了模型一次能读的上限。请少选几行，或换一个上下文更大的模型。",
        ),
        (
            LLMErrorCode.NETWORK,
            "连不上服务。请检查网络，以及设置里的服务地址是否写对"
            "（一般形如 https://api.xxx.com，不要带后面的路径）。",
        ),
        (
            LLMErrorCode.UNKNOWN,
            "服务端出错了，不是你的操作问题。过一会儿再试一次；反复失败就换个模型。",
        ),
    ],
)
def test_b_facing_messages_are_frozen(code: LLMErrorCode, expected: str) -> None:
    assert _USER_MESSAGES[code] == expected


def test_incomplete_run_is_an_error_not_an_exception() -> None:
    svc = service(FAKE_ENV)
    outcome = svc.explain({"objective": "最大化利润"})
    assert outcome.status == "error"
    assert outcome.code == "invalid_request"
    assert outcome.user_message == "这条结果的数据不完整，无法解释"
    assert outcome.text == ""


def test_capability_refusal_is_distinguishable_by_message_prefix() -> None:
    """九类码里没有「能力不够」，B 只能靠文案开头区分——这条守住那个约定。"""
    from mathagent.ai.errors import UnsupportedCapability

    known = UnsupportedCapability("vision", "openai-compatible", known_unsupported=True)
    unknown = UnsupportedCapability("vision", "openai-compatible", known_unsupported=False)

    assert known.code is LLMErrorCode.INVALID_REQUEST
    assert known.user_message.startswith("当前模型不支持")
    assert unknown.user_message.startswith("还不能确认这个模型支持")

    doc = (Path(__file__).resolve().parents[2] / "docs" / "d-b-contract.md").read_text("utf-8")
    assert "以「当前模型不支持」" in doc, "文档里必须写清这个约定，否则 B 只能猜"


def test_key_from_store_reaches_the_ready_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from mathagent.ai.secure_store import MemoryStore

    env = {"MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "https://example.invalid/v1"}
    profile = dataclasses.replace(OPENAI_COMPATIBLE, default_model="deepseek-flash")
    client = LLMClient(profile, transport_returning(""), env, store=MemoryStore())
    client.store.set(OPENAI_COMPATIBLE.name, FAKE_KEY)  # type: ignore[union-attr]
    assert ExplainService(client).settings_state() == ("ready", "可以回答。")


def test_doc_and_code_say_the_same_thing() -> None:
    """契约文档里写的文案必须与代码一致，否则 B 照着文档做会看到另一句话。"""
    doc = (Path(__file__).resolve().parents[2] / "docs" / "d-b-contract.md").read_text("utf-8")
    assert "v1.6（2026-12-03 冻结）" in doc
    assert NOT_CONFIGURED_STREAM in doc
    assert NOT_CONFIRMED_STREAM in doc
    assert "## 2 设置页两态" in doc, "设置页那节应写「两态」"
    assert "build_client" in doc, "公开入口变了，契约里的 import 清单要跟上"
    assert "| `one_shot`" not in doc, "状态表里不该再有 one_shot 这一行"
    for code in (
        LLMErrorCode.AUTH,
        LLMErrorCode.RATE_LIMIT,
        LLMErrorCode.CONTEXT_LENGTH,
        LLMErrorCode.NETWORK,
        LLMErrorCode.INVALID_REQUEST,
    ):
        assert _USER_MESSAGES[code] in doc, f"{code} 的文案改了但文档没跟上"
    for status in ("optimal", "infeasible", "unbounded", "limit_reached", "numerical_failure"):
        assert status in doc


def test_long_result_does_not_bloat_the_prompt() -> None:
    """变量和约束再多，发出去的那句话也要短：超长会撞上下文上限，也白烧钱。"""
    many = {
        "run_id": "run-77",
        "objective": "最大化工时利用",
        "status": "optimal",
        "variables": [{"name": f"x{i}", "value": i, "unit": "批"} for i in range(30)],
        "constraints": [{"text": f"约束{i} ≤ 1", "slack": 0} for i in range(30)],
    }
    line = summary_line(many)
    assert "等 30 项" in line
    assert len(line) < 300, f"摘要 {len(line)} 字，太长了"


def test_empty_model_is_stopped_before_any_request() -> None:
    """模型名空着就别发请求：服务端只会回一段英文，用户看不懂。"""
    calls: list[dict] = []
    transport = transport_returning("data: [DONE]\n\n", calls=calls)
    profile = dataclasses.replace(OPENAI_COMPATIBLE, default_model="")
    client = LLMClient(profile, transport, FAKE_ENV)
    with pytest.raises(LLMError) as info:
        client.complete(LLMRequest(messages=(Message(role="user", text="hi"),), stream=False))
    assert info.value.code is LLMErrorCode.INVALID_REQUEST
    assert info.value.user_message == "还没有选择模型，请在设置里填写。"
    assert calls == [], "本地就该拦住，不该发出去"


def test_solution_shaped_run_is_summarised() -> None:
    """E 的 Solution 原样给过来（values 字典、六个状态词）也要能拼出摘要。"""
    run = {
        "run_id": "run-4",
        "objective_text": "最大化利润",
        "objective": 10,
        "status": "optimal",
        "values": {"甲": 2, "乙": 2},
        "units": {"甲": "批", "乙": "批"},
        "objective_unit": "万元",
    }
    line = summary_line(run)
    assert "最大化利润" in line
    assert "甲 2 批" in line and "乙 2 批" in line
    assert "10万元" in line


def test_six_solver_statuses_have_chinese_words() -> None:
    base = {
        "run_id": "r",
        "objective_text": "最大化利润",
        "objective": 3,
        "values": {"甲": 1},
    }
    expected = {
        "optimal": "求得最优解",
        "infeasible": "无可行解",
        "unbounded": "目标无界",
        "limit_reached": "在时间上限内没解完",
        "numerical_failure": "数值上算不下去",
        "invalid_input": "题目数据有问题",
    }
    for status, word in expected.items():
        line = summary_line({**base, "status": status})
        assert word in line, (status, line)


def test_rate_limit_exposes_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    """429 带 Retry-After 时，界面要能显示「几秒后再试」，而不是只有一句「请稍后」。"""
    calls: list[dict] = []
    transport = transport_returning(
        "",
        status=429,
        headers={"retry-after": "7"},
        calls=calls,
    )
    waited: list[float] = []
    monkeypatch.setattr(transport, "wait", lambda delay, should_stop: waited.append(delay))
    client = LLMClient(
        dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model"), transport, FAKE_ENV
    )
    service = ExplainService(client)
    run = {
        "run_id": "run-4",
        "objective_text": "最大化利润",
        "status": "optimal",
        "values": {"甲": 2},
    }

    outcome = service.explain(run)

    assert outcome.status == "error"
    assert outcome.code == "rate_limit"
    assert outcome.retry_after == 7.0
    assert waited == [7.0, 7.0], "重试两次都该按服务说的 7 秒等，不该自己猜"
    assert outcome.record is not None


def test_numeric_objective_alone_does_not_count_as_a_goal() -> None:
    """E 的 Solution 里 objective 是数字；只有它时摘要无从下笔，该拦下来。"""
    calls: list[dict] = []
    transport = transport_returning("data: [DONE]\n\n", calls=calls)
    client = LLMClient(
        dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model"), transport, FAKE_ENV
    )
    service = ExplainService(client)

    outcome = service.explain({"run_id": "run-9", "status": "optimal", "objective": 10.0})

    assert outcome.status == "error"
    assert outcome.code == "invalid_request"
    assert outcome.user_message == "这条结果的数据不完整，无法解释"
    assert calls == [], "数据不全就别浪费一次请求"


def test_solution_view_feeds_e_objects_into_summary() -> None:
    """E 的 Problem/Solution 不用改，折成记录后摘要就能读。"""
    problem = SimpleNamespace(
        direction="max",
        variables=(SimpleNamespace(id="甲", unit="批"), SimpleNamespace(id="乙", unit="批")),
    )
    solution = SimpleNamespace(
        solve_status=SimpleNamespace(value="optimal"),
        values={"甲": 2.0, "乙": 2.0},
        objective=10.0,
        objective_unit="万元",
    )

    run = run_from_solution(problem, solution, "run-7")
    line = summary_line(run)

    assert run["status"] == "optimal"
    assert "让目标尽量大" in line
    assert "甲 2 批" in line and "乙 2 批" in line
    assert "目标值为 10万元" in line


def test_solution_view_reports_infeasible_in_chinese() -> None:
    problem = {"direction": "min", "variables": [{"id": "机", "unit": "时"}]}
    solution = {"solve_status": "infeasible", "values": {}, "objective": None}

    run = run_from_solution(
        problem,
        solution,
        "run-8",
        goal="让成本尽量低",
        constraints=[{"text": "机时 ≤ 3", "slack": 0}],
    )
    line = summary_line(run)

    assert run["status"] == "infeasible"
    assert "无可行解" in line
    assert "让成本尽量低" in line
    assert "机时 ≤ 3" in line


def test_capability_refusals_speak_chinese() -> None:
    """B 直接把 user_message 显示给用户，不能出现 vision / tools 这种英文。"""
    from mathagent.ai.errors import UnsupportedCapability, capability_label

    known = UnsupportedCapability("vision", "openai-compatible")
    assert "看图" in known.user_message
    assert "vision" not in known.user_message

    unknown = UnsupportedCapability("tools", "openai-compatible", known_unsupported=False)
    assert "工具调用" in unknown.user_message
    assert "tools" not in unknown.user_message

    assert capability_label("json_mode") == "JSON 输出"
    assert capability_label("something-new") == "something-new"


def test_goal_with_trailing_punctuation_does_not_double_up() -> None:
    """「让利润尽量大。」拼进摘要后不该出现「。，」。"""
    line = summary_line({"run_id": "r1", "status": "optimal", "objective_text": "让利润尽量大。"})
    assert "。，" not in line
    assert line.startswith("这次计算的目标是让利润尽量大，")
