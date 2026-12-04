"""补齐分支的硬化测试：这些路径平时不常走，但线上出问题就在这些地方。

覆盖：传输层关闭/空闲超时/连接失败/错误正文读不出来、错误分类的先后顺序、
Anthropic 的纯文本与缺 data_url、工具调用归并的脏形状、.env 的手误写法、
总预算耗尽（还没重试 / 已经吐过正文）、空模型的提示、能力批量校验、
脱敏保留非字符串标量、凭据后端的失败包装。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from mathagent.ai import client as client_module
from mathagent.ai.anthropic_adapter import _content_of, build_payload, parse_stream
from mathagent.ai.capability import Capabilities
from mathagent.ai.client import (
    LLMClient,
    _merge_tool_call,
    env_file_candidates,
    load_env_file,
)
from mathagent.ai.contracts import (
    Attachment,
    Capability,
    ChunkKind,
    FinishReason,
    LLMRequest,
    Message,
)
from mathagent.ai.errors import LLMError, LLMErrorCode, from_status
from mathagent.ai.openai_adapter import build_payload as openai_build_payload
from mathagent.ai.openai_adapter import parse_line
from mathagent.ai.profiles import (
    ANTHROPIC_COMPATIBLE,
    OPENAI_COMPATIBLE,
    api_key_from_env,
    model_note,
    verified_model,
)
from mathagent.ai.redact import redact_mapping
from mathagent.ai.secure_store import ChainStore, KeyringStore, MemoryStore
from mathagent.ai.transport import Transport, _error_from_response
from mathagent.services.api import ExplainService, build_client
from mathagent.services.explain_result import _append_record, summary_line
from mathagent.services.solution_view import run_from_solution

from tests.contract.helpers import FAKE_ENV, transport_returning


def _request(**kwargs: Any) -> LLMRequest:
    base: dict[str, Any] = {"messages": (Message("user", "甲 2 批"),), "model": "m"}
    base.update(kwargs)
    return LLMRequest(**base)


class _RaisingResponse:
    status_code = 200
    headers: ClassVar[dict[str, str]] = {}
    text = ""

    def __init__(self, exc: Exception):
        self._exc = exc

    def read(self) -> None:
        return None

    def iter_lines(self) -> Iterator[str]:
        raise self._exc


class _RaisingClient:
    """流开始时（或读到一半）抛指定异常的假客户端。"""

    def __init__(self, exc: Exception, at_call: bool = False):
        self.exc = exc
        self.at_call = at_call
        self.calls = 0

    def stream(self, *args: object, **kwargs: object) -> Any:
        self.calls += 1
        if self.at_call:
            raise self.exc  # 连接根本没建立起来：DNS 解析失败、端口不通

        exc = self.exc

        class _Ctx:
            def __enter__(self) -> _RaisingResponse:
                return _RaisingResponse(exc)

            def __exit__(self, *self_exc: object) -> None:
                return None

        return _Ctx()


# ---- 传输层 ----


def test_close_closes_underlying_client() -> None:
    class _Client:
        closed = False

        def close(self) -> None:
            self.closed = True

    inner = _Client()
    Transport(client=inner).close()  # type: ignore[arg-type]
    assert inner.closed


def test_wait_honours_stop_after_zero_delay() -> None:
    transport = Transport(client=object())  # type: ignore[arg-type]
    with pytest.raises(LLMError) as info:
        transport.wait(0.0, lambda: True)
    assert info.value.code is LLMErrorCode.CANCELED


def test_idle_timeout_is_a_retryable_network_error() -> None:
    fake = _RaisingClient(httpx.ReadTimeout("read timed out"))
    transport = Transport(client=fake)  # type: ignore[arg-type]
    with pytest.raises(LLMError) as info:
        list(transport.stream_lines("https://example.invalid", {}, {}))
    assert info.value.code is LLMErrorCode.NETWORK
    assert "idle timeout" in info.value.detail
    assert info.value.retryable, "读不到数据的抖动可以重试；连接阶段失败才不该重试"


def test_connect_failure_is_not_retried() -> None:
    fake = _RaisingClient(httpx.ConnectError("getaddrinfo failed"), at_call=True)
    transport = Transport(client=fake)  # type: ignore[arg-type]
    with pytest.raises(LLMError) as info:
        list(transport.stream_lines("https://example.invalid", {}, {}))
    assert info.value.code is LLMErrorCode.NETWORK
    assert not info.value.retryable, "地址/端口写错时重试只是让用户多等"


def test_error_body_that_cannot_be_read_still_reports_status() -> None:
    class _BrokenBody:
        status_code = 429
        headers: ClassVar[dict[str, str]] = {"retry-after": "5"}

        @property
        def text(self) -> str:
            raise httpx.ReadError("body gone")

    error = _error_from_response(_BrokenBody())  # type: ignore[arg-type]
    assert error.code is LLMErrorCode.RATE_LIMIT
    assert error.retry_after == 5.0


# ---- 错误分类 ----


def test_error_str_shows_code_and_detail() -> None:
    error = LLMError(LLMErrorCode.NETWORK, "boom")
    assert str(error) == "[network] boom"


def test_context_length_and_content_filter_are_recognised() -> None:
    assert from_status(413, "").code is LLMErrorCode.CONTEXT_LENGTH
    assert from_status(400, "maximum context length is 8192").code is LLMErrorCode.CONTEXT_LENGTH
    assert from_status(400, "content_filter triggered").code is LLMErrorCode.CONTENT_FILTER
    assert from_status(400, "blocked by safety system").code is LLMErrorCode.CONTENT_FILTER


def test_5xx_wins_over_words_in_the_body() -> None:
    """5xx 正文里恰好出现 safety 也不能降级成不可重试的内容过滤。"""
    error = from_status(503, "upstream safety check timed out")
    assert error.code is LLMErrorCode.UNKNOWN
    assert error.retryable


def test_payment_required_is_auth_with_quota_message() -> None:
    error = from_status(402, "insufficient balance")
    assert error.code is LLMErrorCode.AUTH
    assert error.user_message == "账户额度不足，请先充值或更换密钥。"


def test_unexpected_status_is_protocol_error() -> None:
    assert from_status(418, "teapot").code is LLMErrorCode.PROTOCOL


# ---- Anthropic 适配 ----


def _anthropic_request(**kwargs: Any) -> LLMRequest:
    base: dict[str, Any] = {"messages": (Message("user", "甲 2 批"),), "model": "claude-3-5-sonnet"}
    base.update(kwargs)
    return LLMRequest(**base)


def _anthropic() -> Any:
    return dataclasses.replace(ANTHROPIC_COMPATIBLE, default_model="claude-3-5-sonnet")


def test_text_only_message_becomes_one_text_block() -> None:
    assert _content_of(Message("user", "甲 2 批")) == [{"type": "text", "text": "甲 2 批"}]


def test_attachment_without_data_url_is_rejected_locally() -> None:
    request = _anthropic_request(
        messages=(Message("user", "看图", (Attachment(mime="image/png"),)),)
    )
    with pytest.raises(LLMError) as info:
        build_payload(request, _anthropic())
    assert info.value.code is LLMErrorCode.INVALID_REQUEST
    assert info.value.user_message == "这个服务只接受内嵌图片，请重新选择图片。"


def test_extra_fields_are_merged_into_payload() -> None:
    payload = build_payload(_anthropic_request(), _anthropic(), extra={"top_k": 5})
    assert payload["top_k"] == 5


def test_message_delta_usage_and_stop_reasons() -> None:
    lines = [
        "event: message_delta",
        'data: {"usage":{"output_tokens":7},"delta":{"stop_reason":"refusal"}}',
        "",
    ]
    chunks = list(parse_stream(lines))
    usage = [c for c in chunks if c.kind is ChunkKind.USAGE]
    done = [c for c in chunks if c.kind is ChunkKind.DONE]
    assert usage and usage[0].usage.output_tokens == 7
    assert done and done[0].finish_reason is FinishReason.CONTENT_FILTER

    unknown = list(
        parse_stream(
            [
                "event: message_delta",
                'data: {"delta":{"stop_reason":"sentinel_new_reason"}}',
                "",
            ]
        )
    )
    assert unknown[-1].finish_reason is FinishReason.ERROR


# ---- 工具调用归并 ----


def test_merge_tool_call_fills_gaps_and_tolerates_dirty_shapes() -> None:
    acc = _merge_tool_call(
        [], {"index": 1, "function": "not-a-mapping", "arguments": 5, "id": "c1"}
    )
    assert len(acc) == 2, "index 跳号要补位，否则后面会串到错误的调用上"
    assert acc[0] == {"index": 0, "name": "", "arguments": ""}
    assert acc[1]["arguments"] == "5", "非字符串的参数也要转成字符串"
    assert acc[1]["id"] == "c1"

    acc = _merge_tool_call(acc, {"index": 1, "function": {"name": "calc", "arguments": '{"a":'}})
    assert acc[1]["name"] == "calc"
    assert acc[1]["id"] == "c1", "后续增量没带 id，不能把已有的 id 冲掉"

    appended = _merge_tool_call([], {"index": "x", "name": "odd"})
    assert appended == [{"index": "x", "name": "odd"}], "没有合法 index 就原样保留"


# ---- .env 手误 ----


def test_env_parser_accepts_common_typos(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "=没有键名\n"
        'export KEY1="v1 # 不是注释"\n'
        'KEY2="没闭合的引号\n'
        "KEY3=abc # 行尾注释\n"
        'KEY4="quoted # 保留"\n',
        encoding="utf-8",
    )
    values = load_env_file(env_file)
    assert "" not in values and "没有键名" not in values
    assert values["KEY1"] == "v1 # 不是注释"
    assert values["KEY2"] == "没闭合的引号"
    assert values["KEY3"] == "abc"
    assert values["KEY4"] == "quoted # 保留"


def test_env_candidates_without_appdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("MATHAGENT_ENV_FILE", raising=False)
    monkeypatch.delenv("APPDATA", raising=False)
    assert env_file_candidates(tmp_path) == [tmp_path / ".env"]


# ---- 总预算 ----


def _freeze_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = {"n": 0}

    def fake() -> float:
        # 每次读表都往前跳 1000 秒：complete() 和 stream() 各记一次起点，
        # 预算只有 0.0001 秒，第二次检查就一定超时。
        ticks["n"] += 1
        return ticks["n"] * 1000.0

    monkeypatch.setattr(client_module.time, "monotonic", fake)


def test_budget_checked_before_retrying(monkeypatch: pytest.MonkeyPatch) -> None:
    env = {**FAKE_ENV, "MATHAGENT_LLM_TOTAL_TIMEOUT_S": "0.0001"}
    _freeze_clock(monkeypatch)
    transport = transport_returning("{}", status=500)
    profile = dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model")
    client = LLMClient(profile, transport, env)
    with pytest.raises(LLMError) as info:
        client.complete(_request())
    assert info.value.detail == "retry budget exhausted"
    assert not info.value.retryable
    assert info.value.user_message == (
        "这次回答太久还没结束，已经先停下了。可以再点一次，或者换一个更快的模型。"
    )


def test_budget_stops_a_slow_stream_after_first_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    env = {**FAKE_ENV, "MATHAGENT_LLM_TOTAL_TIMEOUT_S": "0.0001"}
    _freeze_clock(monkeypatch)
    transport = transport_returning(
        'data: {"choices":[{"delta":{"content":"甲"}}]}\n\ndata: [DONE]\n\n'
    )
    profile = dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model")
    client = LLMClient(profile, transport, env)
    with pytest.raises(LLMError) as info:
        client.complete(_request())
    assert info.value.code is LLMErrorCode.NETWORK
    assert "太久" in info.value.user_message


# ---- 设置页提示 ----


def test_empty_model_is_reported_as_not_chosen() -> None:
    assert verified_model(OPENAI_COMPATIBLE, "  ") is None
    assert model_note(OPENAI_COMPATIBLE, "") == "还没有选择模型，请在设置里填写。"


def test_require_all_stops_at_the_first_missing() -> None:
    caps = Capabilities({"stream": Capability.SUPPORTED, "tools": Capability.UNSUPPORTED})
    with pytest.raises(LLMError) as info:
        caps.require_all(["stream", "tools"])
    assert "工具" in info.value.user_message
    Capabilities({"stream": Capability.SUPPORTED}).require_all(["stream"])


# ---- 脱敏与凭据 ----


def test_redact_keeps_non_string_scalars() -> None:
    mapping = {"n": 5, "flag": True, "none": None, "list": [1, "sk-abcdefghijklmnop"]}
    result = redact_mapping(mapping)
    assert result["n"] == 5 and result["flag"] is True and result["none"] is None
    assert result["list"][0] == 1
    assert "sk-abcdefghijklmnop" not in str(result["list"][1])


def test_keyring_store_wraps_backend_failures() -> None:
    class _Broken:
        def get_password(self, service: str, account: str) -> str:
            raise RuntimeError("vault locked")

        def set_password(self, service: str, account: str, secret: str) -> None:
            raise RuntimeError("vault locked")

        def delete_password(self, service: str, account: str) -> None:
            raise RuntimeError("vault locked")

    store = KeyringStore(keyring_module=_Broken())
    for action in (lambda: store.get("x"), lambda: store.set("x", "s"), lambda: store.delete("x")):
        with pytest.raises(LLMError) as info:
            action()
        assert info.value.code is LLMErrorCode.AUTH
        assert info.value.user_message == "无法访问系统的凭据存储，请改用环境变量配置密钥。"


def test_keyring_delete_tolerates_missing_entry() -> None:
    class PasswordDeleteError(Exception):
        pass

    class _Module:
        def delete_password(self, service: str, account: str) -> None:
            raise PasswordDeleteError("no such entry")

    assert KeyringStore(keyring_module=_Module()).delete("x") is None


def test_chain_store_returns_none_when_every_store_is_empty() -> None:
    chain = ChainStore([MemoryStore(), MemoryStore()])
    assert chain.get("x") is None


# ---- 剩余分支：Anthropic 内容块与工具增量 ----


def test_attachment_only_message_has_no_empty_text_block() -> None:
    message = Message(
        "user", "", (Attachment(mime="image/png", data_url="data:image/png;base64,AA"),)
    )
    assert _content_of(message) == [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/png",
                "data": "data:image/png;base64,AA",
            },
        }
    ]


def test_non_tool_content_block_start_and_unknown_delta_are_ignored() -> None:
    lines = [
        "event: content_block_start",
        'data: {"index":0,"content_block":{"type":"text"}}',
        "",
        "event: content_block_delta",
        'data: {"delta":{"type":"signature","signature":"sig"}}',
        "",
        "event: message_stop",
        "data: {}",
        "",
    ]
    chunks = list(parse_stream(lines))
    assert [c.kind for c in chunks] == [ChunkKind.DONE], "不认识的块类型跳过，别当成正文"


def test_message_delta_without_stop_reason_waits_for_message_stop() -> None:
    lines = [
        "event: message_delta",
        'data: {"usage":{"output_tokens":3}}',
        "",
        "event: message_stop",
        "data: {}",
        "",
    ]
    chunks = list(parse_stream(lines))
    assert [c.kind for c in chunks] == [ChunkKind.USAGE, ChunkKind.DONE]
    assert chunks[-1].finish_reason is None, "message_stop 只表示结束，不给原因"


def test_tool_delta_with_only_name_keeps_empty_arguments() -> None:
    acc = _merge_tool_call([], {"index": 0, "name": "calc"})
    assert acc == [{"index": 0, "name": "calc", "arguments": ""}]


def test_done_without_finish_reason_defaults_to_stop() -> None:
    transport = transport_returning(
        'data: {"choices":[{"delta":{"content":"甲"}}]}\n\ndata: [DONE]\n\n'
    )
    profile = dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model")
    response = LLMClient(profile, transport, FAKE_ENV).complete(_request())
    assert response.text == "甲"
    assert response.finish_reason is FinishReason.STOP


# ---- 设置页与摘要的脏输入 ----


def test_api_key_from_env_returns_stripped_key() -> None:
    key = api_key_from_env(OPENAI_COMPATIBLE, {OPENAI_COMPATIBLE.api_key_env: "  sk-abc  "})
    assert key == "sk-abc"


def test_summary_rejects_incomplete_runs() -> None:
    """缺必填字段时如实拒绝，这是契约要求的「数据不完整」，不能编个数字糊过去。"""
    for run in (
        {"status": "optimal", "objective_text": "最大化利润"},
        {"run_id": "r", "status": "optimal"},
        {"run_id": "r", "status": None, "objective_text": "x"},
    ):
        with pytest.raises(LLMError) as info:
            summary_line(run)
        assert info.value.code is LLMErrorCode.INVALID_REQUEST
        assert info.value.user_message == "这条结果的数据不完整，无法解释"


def test_summary_survives_dirty_run_shapes() -> None:
    """字段齐全但值是脏的：摘要里不许出现 None / nan / inf / ?。

    每一条都必须真的走到拼摘要那一步——缺字段的用例单独放，
    否则「什么都抛异常」会让这个测试看起来过了、其实一行都没执行。
    """
    dirty_runs: list[dict[str, Any]] = [
        {
            "run_id": "r1",
            "status": "infeasible",
            "objective_text": "最小化成本",
            "objective_value": None,
            "variables": [{"name": None, "value": None, "unit": 5}],
            "constraints": [{"text": None, "slack": None}],
        },
        {
            "run_id": "r2",
            "status": "optimal",
            "objective_text": "最大化利润",
            "objective_value": float("nan"),
            "variables": [{"name": "甲", "value": float("inf"), "unit": 5}],
        },
        {
            "run_id": "r3",
            "status": "optimal",
            "objective_text": "x",
            "objective_value": 3,
            "variables": [{"name": 5, "value": "abc"}],
            "constraints": [{"text": 5, "slack": "soon"}, "字符串项"],
        },
    ]
    for run in dirty_runs:
        text = summary_line(run)
        for bad in ("None", "nan", "inf", "?"):
            assert bad not in text, f"脏值漏进了给模型的摘要：{bad!r} in {text!r}"


def test_summary_words_for_missing_details() -> None:
    """缺名字、缺数值、缺剩余量时都用中性说法，不能把 None 念给模型。"""
    text = summary_line(
        {
            "run_id": "r",
            "status": "infeasible",
            "objective_text": "x",
            "variables": [{"name": None, "value": None}],
            "constraints": [{"text": None, "slack": None}],
        }
    )
    assert "某个变量 （没有数值）" in text
    assert "某个约束（剩余量没有给出）" in text


def test_summary_reports_unknown_status_in_words() -> None:
    """状态词不在表里时也要说人话，不能把原始字符串直接丢给模型。"""
    text = summary_line({"run_id": "r", "status": "mystery", "objective_text": "最大化利润"})
    assert "这个状态 D 还不认识" in text
    assert "mystery" in text


def test_summary_ignores_non_list_variables_and_constraints() -> None:
    """存坏的工程数据里这两个字段可能是数字/字符串，不能让解释流程崩掉。"""
    runs: list[dict[str, Any]] = [
        {
            "run_id": "r",
            "status": "optimal",
            "objective_text": "x",
            "variables": 5,
            "constraints": 5,
        },
        {
            "run_id": "r",
            "status": "optimal",
            "objective_text": "x",
            "variables": "不是列表",
            "constraints": "不是列表",
        },
        {
            "run_id": "r",
            "status": "optimal",
            "objective_text": "x",
            "variables": {"甲": 2},
            "constraints": {"a": 1},
        },
    ]
    for run in runs:
        text = summary_line(run)
        assert isinstance(text, str)
        for bad in ("None", "nan", "?"):
            assert bad not in text, f"脏值漏进了给模型的摘要：{bad!r} in {text!r}"


def test_summary_falls_back_to_values_when_variables_is_not_a_list() -> None:
    """E 的 Solution 用 values 字典；variables 是脏数据时不能挡住这个来源。"""
    text = summary_line(
        {
            "run_id": "r",
            "status": "optimal",
            "objective_text": "最大化利润",
            "variables": 5,
            "values": {"甲": 2},
            "units": {"甲": "批"},
        }
    )
    assert "甲 2 批" in text


def test_merge_tool_call_rejects_index_out_of_range() -> None:
    acc = [{"index": 0, "name": "first", "arguments": ""}]
    got = _merge_tool_call(acc, {"index": -1, "name": "evil", "arguments": "x"})
    assert got[0]["name"] == "first", "负数 index 不能改到上一条调用"
    assert len(got) == 2

    huge = _merge_tool_call([], {"index": 10**9, "name": "b"})
    assert len(huge) == 1, "过大的 index 不能触发补位循环"

    flag = _merge_tool_call([], {"index": True, "name": "b"})
    assert flag == [{"index": True, "name": "b"}], "bool 也是 int，但不能当 index 用"


def test_sse_null_heartbeat_is_ignored() -> None:
    """网关拿 null 当心跳：跳过，不当错误、也不崩。"""
    assert parse_line("data: null") == []


def test_sse_unknown_payload_shape_is_a_protocol_error() -> None:
    """data 是数组/字符串说明对面不是这个协议，要报 protocol 而不是 AttributeError。"""
    with pytest.raises(LLMError) as caught:
        parse_line("data: []")
    assert caught.value.code is LLMErrorCode.PROTOCOL


def test_sse_unexpected_field_types_are_skipped() -> None:
    """usage/choices/delta/tool_calls 类型不对时跳过，不 .get 到崩。"""
    assert parse_line('data: {"usage": "x", "choices": {"0": {}}}') == []
    dirty = 'data: {"choices": [5, {"delta": "x"}, {"delta": {"content": ["a"], "tool_calls": 5}}]}'
    assert parse_line(dirty) == []

    mixed = 'data: {"choices": [{"delta": {"content": "hi", "tool_calls": [1, {"index": 0}]}}]}'
    one = parse_line(mixed)
    assert [chunk.kind for chunk in one] == [ChunkKind.TEXT_DELTA, ChunkKind.TOOL_DELTA]
    assert one[0].text == "hi"


def test_anthropic_non_object_event_data_is_a_protocol_error() -> None:
    """event 名对了、data 却是 null：必须报 protocol，不能 AttributeError。"""
    with pytest.raises(LLMError) as caught:
        list(parse_stream(["event: message_start", "data: null", ""]))
    assert caught.value.code is LLMErrorCode.PROTOCOL


def test_model_name_is_stripped_before_sending() -> None:
    """设置页留下的首尾空格不该把请求打成 400。"""
    request = LLMRequest(messages=(Message("user", "甲 2 批"),), model="  deepseek-flash  ")
    openai = openai_build_payload(request, OPENAI_COMPATIBLE)
    assert openai["model"] == "deepseek-flash"

    anthropic_request = LLMRequest(messages=(Message("user", "甲 2 批"),), model="")
    anthropic_request = dataclasses.replace(anthropic_request, model=" claude-3-5-sonnet ")
    anthropic = build_payload(anthropic_request, ANTHROPIC_COMPATIBLE)
    assert anthropic["model"] == "claude-3-5-sonnet"


def test_solution_view_survives_dirty_e_objects() -> None:
    """E 的字段存坏时（variables 是数字、values 不是映射、status 缺失）不崩。"""
    run = run_from_solution(
        {"direction": "max", "variables": 5},
        {"values": 7, "solve_status": None},
        "run-dirty",
    )
    assert run["values"] == {}
    assert run["status"] == "", "缺状态要留空，不能变成字符串 None"

    with pytest.raises(LLMError) as caught:
        summary_line(run)
    assert caught.value.code is LLMErrorCode.INVALID_REQUEST
    assert "数据不完整" in caught.value.user_message


@dataclasses.dataclass(frozen=True)
class _FrozenRun:
    status: str = "optimal"


def test_append_record_tolerates_frozen_run() -> None:
    """只读记录挂不上解释也不能抛：文字已经给用户了，记录还在 outcome.record 里。"""
    _append_record(_FrozenRun(), {"status": "ok"})


def test_build_client_carries_the_chosen_model() -> None:
    """内置档位 default_model 是空的：B 必须能通过公开入口把模型带进来。"""
    client = build_client(
        "openai",
        "  deepseek-flash  ",
        env={"MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "https://api.deepseek.com"},
        store=MemoryStore({"openai-compatible": "sk-test"}),
    )
    assert client.profile.protocol == "openai"
    assert client.profile.default_model == "deepseek-flash"
    assert ExplainService(client).settings_state() == ("ready", "可以回答。")

    anthropic = build_client("anthropic", "claude-3-5-sonnet", env={})
    assert anthropic.profile.protocol == "anthropic"
    assert build_client("anthropic-compatible", "m", env={}).profile.protocol == "anthropic"
    assert build_client(" OpenAI-Compatible ", "m", env={}).profile.protocol == "openai"


def test_build_client_falls_back_to_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """env 不传时要和直接构造一样读本机 .env，别把「用户级配置」这条兜底丢了。"""
    for name in (
        "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE",
        "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE",
    ):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / "d.env"
    env_file.write_text(
        "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE=https://api.example.com\n"
        "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE=sk-from-file\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MATHAGENT_ENV_FILE", str(env_file))

    client = build_client("openai", "deepseek-flash")
    assert ExplainService(client).settings_state() == ("ready", "可以回答。")


def test_build_client_rejects_unknown_protocol() -> None:
    """写错接口类型要当场说清楚，而不是悄悄按 OpenAI 兼容发出去。"""
    with pytest.raises(LLMError) as caught:
        build_client("gemini", "m", env={})
    assert caught.value.code is LLMErrorCode.INVALID_REQUEST
    assert "OpenAI 兼容" in caught.value.user_message
