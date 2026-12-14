"""Control skill, MCP lifecycle, provenance and isolated reasoning streams."""

import json

import pytest
from mathagent.ai.profiles import capabilities_for
from mathagent.ai.secure_store import MemoryStore
from mathagent.services import providers, script_assistant
from mathagent.services.assistant_progress import ThinkingPreview
from mathagent.services.control_skills import SKILLS, match_control, parse_form
from mathagent.services.model_mcp import ModelServer, ModelTools
from mathagent.services.model_script import EXAMPLES
from mathagent.services.providers import Connection, provider_client
from mathagent.services.script_assistant import generate_script
from mathagent.solvers.time_domain import simulate

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, read_fixture, transport_returning
from tests.contract.test_studio_providers import stream


@pytest.mark.parametrize(
    ("name", "protocol", "model", "enabled"),
    [
        ("deepseek", "openai", "deepseek-flash", True),
        ("qwen", "openai", "qwen-plus", False),
        ("deepseek-anthropic", "anthropic", "deepseek-flash", False),
        ("qwen-anthropic", "anthropic", "qwen-plus", False),
    ],
)
def test_thinking_to_skill(monkeypatch, name, protocol, model, enabled):
    monkeypatch.setattr(providers, "default_env", lambda: {})
    config = Connection(name, FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"], model)
    client = provider_client(config, MemoryStore({config.account: FAKE_KEY}))
    calls = []
    client.transport = transport_returning(read_fixture(protocol + "_thinking.sse"), calls=calls)
    monkeypatch.setattr(script_assistant, "provider_client", lambda _: client)
    trace, steps = [], []
    draft, snapshot = generate_script(
        config,
        "请模拟一台小型有刷驱动器到1250转",
        "",
        lambda: False,
        thinking=trace.append,
        progress=steps.append,
    )
    assert trace[-1] == "核对目标转速，选择直流模型。"
    assert "核对目标" not in str(snapshot) + draft.source and "hidden" not in str(trace)
    assert draft.model.target == pytest.approx(1250)
    assert snapshot["provider"] == name and snapshot["skill"] == "motor_pid"
    assert any("MCP" in step for step in steps)
    payload = json.loads(calls[0]["body"])
    assert capabilities_for(config.profile, model).supports("thinking") == enabled
    assert payload.get("thinking") == ({"type": "enabled"} if enabled else None)
    assert "tools" not in payload and "motor_pid" in str(payload)


def test_external_assumptions_and_allowlist(monkeypatch):
    monkeypatch.setattr(providers, "default_env", lambda: {})
    config = Connection("qwen", FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"], "qwen-plus")
    client = provider_client(config, MemoryStore({config.account: FAKE_KEY}))
    monkeypatch.setattr(script_assistant, "provider_client", lambda _: client)

    def replay(action, context=""):
        client.transport = transport_returning(stream(json.dumps(action)))
        return generate_script(config, "试算", context, lambda: False)

    draft, snap = replay({"model": next(iter(EXAMPLES.values())), "assumptions": "合成样本\nx=1"})
    assert draft.source.startswith("# 试算假设") and snap["assumptions"] == "合成样本 x=1"
    for name, values in (("exec", {}), ("tank_pid", {"other": 0}), ("motor_pid", {"l": False})):
        with pytest.raises(ValueError):
            replay({"tool": name, "arguments": values})
    with pytest.raises(ValueError):
        replay({"tool": "motor_pid", "arguments": {}}, "existing")


def test_reasoning_split_redaction():
    trace = []
    preview = ThinkingPreview(trace.append)
    preview.push("检查 " + FAKE_KEY[:10])
    preview.push(FAKE_KEY[10:] + " 138000")
    preview.push("01234")
    preview.finish()
    assert FAKE_KEY not in str(trace) and "13800001234" not in str(trace)
    assert "****" in trace[-1]


@pytest.mark.parametrize(
    ("sentence", "skill", "goal"),
    [
        ("我要建一个电机的pid", "motor_pid", 1500),
        ("直流电机调速 PID，目标转速 1000 rpm，电压 24 V，采样周期1ms", "motor_pid", 1000),
        ("温度控制 PID", "thermal_pid", 60),
        ("水箱液位 PID", "tank_pid", 1.2),
    ],
)
def test_local_control(sentence, skill, goal):
    draft, snapshot = generate_script(Connection("qwen"), sentence, "", lambda: False)
    assert snapshot["skill"] == skill and snapshot["provider"] == "local"
    assert "示例" in draft.source
    assert simulate(draft.model).output[-1] == pytest.approx(goal, abs=0.01)


def test_keep_context_and_refuse_ambiguous_input():
    for text in (
        "不要电机PID",
        "电机位置PID",
        "交流电机PID",
        "电机PID，限制电流2A",
        "温度PID调节水箱液位",
    ):
        assert match_control(text) is None
    with pytest.raises(ValueError, match="重复"):
        match_control("电机 PID 2000 rpm，1000 rpm")
    config = Connection("deepseek")
    with pytest.raises(ValueError, match="取消"):
        generate_script(config, "电机PID", "", lambda: True)
    with pytest.raises(ValueError, match="电压"):
        generate_script(config, "电机PID 0V", "", lambda: False)
    draft, snap = generate_script(
        config,
        "改成1200转，Ki=0.1",
        "",
        lambda: False,
        previous="motor_pid",
        supplied={"voltage": 24, "kp": 0.03},
    )
    assert draft.model.parameters == pytest.approx([0.03, 0.1, 0.00005])
    assert snap["specified"]["voltage"] == 24 and draft.model.target == pytest.approx(1200)


def test_mcp_lifecycle_and_validation():
    server = ModelServer()
    assert server.handle({})["error"]["code"] == -32600
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert server.handle(request)["error"]["code"] == -32002
    tools = ModelTools()
    assert {tool["name"] for tool in tools.tools} == set(SKILLS) | {"fit_samples"}
    assert tools.server.handle({**request, "method": "ping"})["result"] == {}
    assert tools.server.handle({**request, "method": "execute"})["error"]["code"] == -32601
    for args in ({"dt": 0.003}, {"dt": 1e-9}, {"target": float("inf")}, {"target": "50"}, {"l": 0}):
        with pytest.raises(ValueError):
            tools.call("motor_pid", args)
    with pytest.raises(ValueError):
        tools.call("arbitrary", {})


def test_units_limits_and_followup():
    config = Connection("deepseek")
    args = parse_form("motor_pid", {"dt": "2 ms", "r": "1.8 Ω", "l": "5mH", "voltage": "24000mV"})
    assert args == pytest.approx({"dt": 0.002, "r": 1.8, "l": 0.005, "voltage": 24})
    assert parse_form("tank_pid", {"target": "125 cm"}) == pytest.approx({"target": 1.25})
    assert parse_form("thermal_pid", {"target": "50 ℃", "duration": "2min"}) == pytest.approx(
        {"target": 50, "duration": 120}
    )
    with pytest.raises(ValueError, match="转速"):
        parse_form("motor_pid", {"target": "20 V"})
    for text in ("电机PID，目标3000转，12V", "温控PID 10度", "液位PID 250cm"):
        _, snap = generate_script(config, text, "", lambda: False)
        assert "稳态范围" in snap["operating_limit"]
    draft, _ = generate_script(
        config,
        "帮我建一个直流电机闭环PID控制器，没有数据，R=2Ω，L=5mH，目标1200转",
        "",
        lambda: False,
    )
    assert draft.model.target == pytest.approx(1200)
    assert draft.model.a[0][0] == pytest.approx(-400)
    draft, _ = generate_script(config, "改为1600", "", lambda: False, previous="motor_pid")
    assert draft.model.target == pytest.approx(1600)


def test_fit_without_formula():
    config = Connection("qwen")
    draft, snapshot = generate_script(
        config, "做一个直线拟合\n时间,读数\n1,2\n2，4\n3\t6", "", lambda: False
    )
    assert draft.model.formula == "a*x + b"
    assert "assumptions" not in snapshot
    assert list(draft.model.y) == pytest.approx([2, 4, 6])
    draft, snapshot = generate_script(config, "做一个二次拟合", "", lambda: False)
    assert "合成" in snapshot["assumptions"] and "合成" in draft.source
    for data in ("1,2\n1,3", "1,2\n2,NaN", "1\t2\t3", "1,2\n2,3\n3,", ""):
        with pytest.raises(ValueError):
            ModelTools().call("fit_samples", {"curve": "直线", "samples": data})
    with pytest.raises(ValueError, match="取消"):
        ModelTools(lambda: True).call("fit_samples", {"curve": "直线"})
