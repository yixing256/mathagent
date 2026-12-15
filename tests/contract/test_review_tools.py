import json
from dataclasses import replace

import pytest
from mathagent.ai.client import LLMClient
from mathagent.ai.contracts import Call, Capability, Message, check_tools
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE, OPENAI_COMPATIBLE
from mathagent.ai.secure_store import MemoryStore
from mathagent.core.book import Draft
from mathagent.core.contracts import RunRecord
from mathagent.services import providers
from mathagent.services.chats import Chats, Thread
from mathagent.services.model_codec import encode_solution
from mathagent.services.model_script import EXAMPLES, parse_script
from mathagent.services.review_mcp import ReviewServer, ReviewTools, answer, available, call_of
from mathagent.services.trials import Trials, metrics
from mathagent.solvers import solve

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, profile_with, transport_sequence
from tests.contract.test_studio_providers import stream

SOURCE = list(EXAMPLES.values())[-1]


def trial(source=SOURCE):
    return Trials(Draft("测试", source), lambda: False, lambda _: None)


def response(protocol):
    if protocol == "openai":
        delta = {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "abc",
                    "type": "function",
                    "function": {"name": "get_parameters", "arguments": "{}"},
                }
            ]
        }
        return (
            "data: "
            + json.dumps({"choices": [{"delta": delta, "finish_reason": "tool_calls"}]})
            + "\n\n"
        )
    body = [
        (
            "content_block_start",
            {
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "abc",
                    "name": "get_parameters",
                    "input": {},
                },
            },
        ),
        (
            "content_block_delta",
            {"index": 1, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
        ),
        ("message_delta", {"delta": {"stop_reason": "tool_use"}}),
    ]
    return "".join(f"event: {event}\ndata: {json.dumps(data)}\n\n" for event, data in body)


@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
def test_complete_turn(protocol):
    calls = []
    profile = OPENAI_COMPATIBLE if protocol == "openai" else ANTHROPIC_COMPATIBLE
    verified = replace(profile_with(profile, tools=Capability.SUPPORTED), default_model="fixture")
    transport = transport_sequence(
        [
            (200, response(protocol)),
            (200, stream("完成", protocol)),
            (200, stream("继续", protocol)),
        ],
        calls,
    )
    client = LLMClient(verified, transport, FAKE_ENV)
    server = ReviewServer(trial(), lambda: None)
    history = [("我", "参数")]
    assert answer(client, history, server, lambda: False, print) == "完成"
    history.extend([("助手", "完成"), ("我", "还有吗")])
    assert (
        answer(client, history, ReviewServer(server.trial, lambda: None), lambda: False, print)
        == "继续"
    )
    first, second, third = (json.loads(c["body"]) for c in calls)
    assert len(first["tools"]) == 6
    assert "2.4" not in str(first) and "2.4" not in str(third)
    assert "2.4" in str(second)
    last = second["messages"][-1]
    if protocol == "openai":
        assert last["tool_call_id"] == "abc" and last["role"] == "tool"
    else:
        assert last["content"][0]["tool_use_id"] == "abc"
    bad = LLMClient(
        replace(profile, default_model="fixture"),
        transport_sequence([(200, response(protocol))]),
        FAKE_ENV,
    )
    with pytest.raises(ValueError):
        answer(bad, history, server, lambda: False, print)


def test_scope_series():
    trials = trial(SOURCE.replace("400", "20000"))
    result = solve(parse_script(trials.draft.source).model)
    record = RunRecord(
        "one",
        "task",
        "done",
        "now",
        {},
        encode_solution(result),
        input_snapshot=trials.draft.snapshot(),
    )
    tools = ReviewTools(ReviewServer(trials, lambda: record))
    assert json.loads(tools.call("get_context", {}))["revision"] == 1
    assert json.loads(tools.call("get_parameters", {"run": True})) == {}
    assert json.loads(tools.call("get_result", {}))["next"] == 12000
    offset = 0
    data = []
    while offset is not None:
        chunk = json.loads(tools.call("read_series", dict(offset=offset, limit=1024)))
        data.extend(zip(chunk["time"], chunk["output"], chunk["control"], strict=True))
        offset = chunk["next"]
    assert len(data) == 20001
    assert data == list(zip(result.time, result.output, result.control, strict=True))
    for name, args in (
        ("read_series", {"limit": 5000}),
        ("get_result", dict(project="other")),
        ("get_context", {"offset": -1}),
        ("get_parameters", {"run": 0}),
        ("read_series", {"offset": 20001}),
        ("propose_changes", {"number": 0}),
        ("write", {}),
    ):
        with pytest.raises(ValueError):
            tools.call(name, args)
    wrong = ReviewTools(ReviewServer(trial(), lambda: record))
    with pytest.raises(ValueError):
        wrong.call("get_result", {})


def test_boundaries():
    one = Message("assistant", calls=(Call("a", "get_context", {}),))
    reply = Message("tool", "ok", reply_to="a")
    check_tools((one, reply))
    for sequence in ((one,), (reply,), (one, reply, one), (one, Message("user", "a"))):
        with pytest.raises(ValueError):
            check_tools(sequence)
    for bad in ({}, {"name": "tool", "id": "a", "arguments": "[]"}):
        with pytest.raises(ValueError):
            call_of(bad)


def test_trials():
    t = trial()
    server = ReviewServer(t, lambda: None)
    tools = ReviewTools(server)
    changes = dict(parameters=[1, 1, 0])
    assert json.loads(tools.call("run_trial", dict(changes=changes)))["number"] == 1
    assert json.loads(tools.call("propose_changes", dict(number=1)))["changes"] == changes
    assert t.draft.source == SOURCE
    for bad in (dict(target=55), dict(parameters=[1, 2]), dict(parameters=[1, 2, 1e8])):
        with pytest.raises(ValueError):
            t.evaluate(bad)
    t.stop = lambda: True
    with pytest.raises(InterruptedError):
        t.evaluate({})
    t = trial()
    best = t.tune(5)
    assert t.chosen == best and t.count <= 16
    assert t.draft.source == SOURCE
    assert best.scores["overshoot_pct"] <= 5
    zero = replace(best.curve, target=best.curve.output[0])
    assert metrics(zero)["overshoot_pct"] is None
    assert metrics(replace(zero, scores={"overshoot": 0}))["settling_time"] is None
    with pytest.raises(ValueError):
        t.tune(-1)
    lin = trial(list(EXAMPLES.values())[1])
    assert lin.evaluate({"rhs": [120, 130]}).scores["objective"] > 0
    fit = trial(next(iter(EXAMPLES.values())))
    v = {"a": [55, 0, 120], "k": [0.2, 0, 2], "b": [15, 0, 40]}
    assert fit.evaluate({"variables": v}).scores["rss"] >= 0
    with pytest.raises(ValueError):
        fit.evaluate({"variables": {}})


def test_private_archive(tmp_path):
    db = Chats(tmp_path / "private.sqlite")
    scope = ("review", "project", "model")
    chat = Thread(scope)
    chat.add("我", "调参" + FAKE_KEY)
    chat.add("助手", "<think>hidden</think>完成")
    db.save(chat)
    db = Chats(db.path)
    assert db.listing(scope, "完成")[0][0] == chat.key
    for other in (
        ("studio", "project", "model"),
        ("review", "other", "model"),
        ("review", "project", "other"),
    ):
        assert not db.listing(other)
        with pytest.raises(ValueError):
            db.load(other, chat.key)
    copy = db.load(scope, chat.key)
    copy.title = "新标题"
    db.save(copy)
    assert db.listing(scope)[0][1] == "新标题"
    file = tmp_path / "对话.txt"
    copy.export(file)
    assert "hidden" not in file.read_text(encoding="utf-8")
    assert FAKE_KEY.encode() not in db.path.read_bytes()
    db.delete(scope, chat.key)
    assert not db.listing(scope)


def test_archive_rebinds_all_models_and_both_assistants(tmp_path):
    db = Chats(tmp_path / "history.sqlite")
    for assistant in ("studio", "review"):
        for model in ("", "m1", "m2"):
            thread = Thread((assistant, "temporary", model))
            thread.add("我", model or "project")
            db.save(thread)
    other = Thread(("review", "other", "m1"))
    other.add("我", "other project")
    db.save(other)
    db.rebind("temporary", "saved")
    for assistant in ("studio", "review"):
        for model in ("", "m1", "m2"):
            assert not db.listing((assistant, "temporary", model))
            assert len(db.listing((assistant, "saved", model))) == 1
    assert db.load(other.scope, other.key) == other


@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
def test_local_events_never_leave_workspace(protocol):
    calls = []
    profile = OPENAI_COMPATIBLE if protocol == "openai" else ANTHROPIC_COMPATIBLE
    client = LLMClient(
        replace(profile, default_model="fixture"),
        transport_sequence([(200, stream("完成", protocol))], calls),
        FAKE_ENV,
    )
    history = [
        ("我", "前一个问题"),
        ("助手", "前一个回答"),
        ("我", "本机试算：超调不超过 3.52%"),
        ("助手", "本机回复"),
        ("本机试算", "本机设置"),
        ("本机结果", "本机结果"),
        ("试算对比", "Kp 7.61 → 1.9"),
        ("已采纳", "候选 5"),
        ("提示", "私密错误"),
        ("我", "如何调整参数"),
    ]
    assert answer(client, history, None, lambda: False, print) == "完成"
    payload = str(json.loads(calls[0]["body"])["messages"])
    assert "前一个回答" in payload and "如何调整参数" in payload
    for private in ("本机", "3.52", "Kp", "候选", "私密错误"):
        assert private not in payload


@pytest.mark.parametrize("name", ["deepseek", "qwen", "qwen-anthropic", "deepseek-anthropic"])
def test_probe_requires_both_protocol_steps_and_exact_endpoint(monkeypatch, name):
    monkeypatch.setattr(providers, "default_env", lambda: {})
    monkeypatch.setattr(providers, "_preset_address", lambda _: "")
    monkeypatch.setattr(providers, "randrange", lambda *_: 496531)
    address = FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"]
    config = providers.Connection(name, address, providers.Connection(name).profile.default_model)
    vault = MemoryStore()
    calls = []
    tool_call = response(config.protocol).replace("get_parameters", "test_number")
    sequence = transport_sequence(
        [
            (200, stream("普通回复", config.protocol)),
            (200, tool_call),
            (200, stream("bad", config.protocol)),
            (200, tool_call),
            (200, stream("496531", config.protocol)),
        ],
        calls,
    )
    op = providers.open_client
    monkeypatch.setattr(providers, "open_client", lambda p, env: op(p, env, sequence))

    def check():
        return providers.configure_provider(
            config, FAKE_KEY, True, lambda: False, vault, check_tools=True
        )

    with pytest.raises(ValueError, match="没有按要求"):
        check()
    with pytest.raises(ValueError, match="没有正确读取"):
        check()
    assert not available(config)
    verified = check()
    assert available(verified)
    assert not available(replace(verified, address=config.address + "/other"))
    assert not available(replace(verified, model=config.model + "-suffix"))
    assert not available(
        replace(verified, name=name + "-anthropic" if "-" not in name else name.split("-")[0])
    )
    assert vault.get(verified.account) is None
    for call in calls:
        payload = json.loads(call["body"])
        assert len(payload["tools"]) == 1 and "test_number" in str(payload)
        assert "get_parameters" not in str(payload) and "get_result" not in str(payload)
    assert len(calls) == 5
    monkeypatch.setattr(
        providers, "default_env", lambda: {verified.profile.base_url_env: address + "/other"}
    )
    alternate = providers.provider_client(verified, vault)
    assert alternate.profile.tested_tools == ""
