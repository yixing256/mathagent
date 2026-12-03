"""回归：第四轮自查的三处修复，每条一个用例钉住。

1. `explanations` 是 null / 字符串时，落一条解释不能以 AttributeError 收场；
2. 摘要里的脏值（NaN、None、缺失变量名、未知状态）必须说人话；
3. 网关发 `data: {"error": null}` 当心跳时，不能把它当错误帧。
4. 记事本存的 UTF-8 .env 带 BOM，键名不能被 BOM 污染。
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from mathagent.ai.client import LLMClient, load_env_file
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.openai_adapter import parse_line
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.services.explain_result import ExplainService, summary_line

from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning


def profile_with_model() -> Any:
    return dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model")


def service(sse: str | None = None) -> ExplainService:
    transport = transport_returning(sse or read_fixture("openai_stream.sse"))
    return ExplainService(LLMClient(profile_with_model(), transport, FAKE_ENV))


def base_run(**extra: Any) -> dict[str, Any]:
    run: dict[str, Any] = {
        "run_id": "run-1",
        "objective": "最大化利润",
        "status": "optimal",
        "variables": [{"name": "甲", "value": 2, "unit": "批"}],
        "objective_value": 10,
        "objective_unit": "万元",
    }
    run.update(extra)
    return run


# ---- 1. explanations 不是列表也不能崩 ----


@pytest.mark.parametrize("dirty", [None, "上次的解释", {"run_id": "old"}, 3])
def test_null_or_junk_explanations_is_replaced_by_a_list(dirty: Any) -> None:
    run = base_run(explanations=dirty)
    outcome = service().explain(run)
    assert outcome.status == "ok"
    assert isinstance(run["explanations"], list)
    assert run["explanations"][0]["run_id"] == "run-1"
    assert run["explanations"][0]["text"] == outcome.text


def test_missing_explanations_key_is_created() -> None:
    run = base_run()
    assert "explanations" not in run
    service().explain(run)
    assert len(run["explanations"]) == 1


@dataclasses.dataclass
class Record:
    """A 的工程记录是对象，不是 dict。"""

    run_id: str
    status: str = "optimal"
    objective_text: str = "最大化利润"
    explanations: Any = None


def test_object_record_with_null_explanations_is_repaired() -> None:
    record = Record("run-7")
    outcome = service().explain(record)  # type: ignore[arg-type]
    assert outcome.status == "ok"
    assert isinstance(record.explanations, list)
    assert record.explanations[0]["run_id"] == "run-7"


# ---- 2. 摘要里的脏值要说人话 ----


def test_nan_and_missing_values_do_not_leak_into_summary() -> None:
    run = base_run(
        variables=[
            {"name": "甲", "value": float("nan"), "unit": "批"},
            {"name": "乙", "value": float("inf"), "unit": "批"},
            {"name": "丙", "unit": "批"},
            {"value": 4, "unit": "批"},
        ],
        objective_value=None,
    )
    text = summary_line(run)
    for dirt in ("nan", "inf", "None", "?"):
        assert dirt not in text
    assert "（没有数值）" in text
    assert "某个变量" in text


def test_unknown_status_gets_a_chinese_fallback() -> None:
    text = summary_line(base_run(status="weird_status"))
    assert "weird_status" in text, "原始状态要保留，方便排查"
    assert "这个状态 D 还不认识" in text


def test_constraint_line_has_no_placeholder() -> None:
    run = base_run(constraints=[{"text": "产能上限"}, {"slack": 3}])
    text = summary_line(run)
    assert "?" not in text
    assert "产能上限" in text
    assert "某个约束" in text
    assert "剩余 3" in text


def test_numeric_unit_is_not_pasted_onto_the_value() -> None:
    text = summary_line(base_run(objective_unit=5))
    assert "目标值为 10。" in text


def test_integral_float_is_printed_without_point() -> None:
    text = summary_line(base_run(objective_value=10.0))
    assert "目标值为 10万元。" in text
    assert "10.0" not in text


# ---- 3. error: null 是心跳，不是错误帧 ----


def test_null_error_frame_is_skipped() -> None:
    chunks = parse_line('data: {"error": null, "choices": [{"delta": {"content": "好"}}]}')
    assert [c.text for c in chunks if c.text] == ["好"]


def test_non_mapping_error_frame_is_protocol_error() -> None:
    with pytest.raises(LLMError) as info:
        parse_line('data: {"error": "boom"}')
    assert info.value.code is LLMErrorCode.PROTOCOL
    assert info.value.retryable is False


def test_error_object_still_becomes_a_real_error() -> None:
    with pytest.raises(LLMError) as info:
        parse_line('data: {"error": {"type": "invalid_request_error", "message": "bad"}}')
    assert info.value.code is LLMErrorCode.INVALID_REQUEST


# ---- 4. 带 BOM 的 .env ----


def test_env_file_with_bom_keeps_the_key_intact(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE=deepseek-flash\n",
        encoding="utf-8-sig",  # 记事本存「UTF-8」就是这个
    )
    values = load_env_file(env_file)
    assert values["MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE"] == "deepseek-flash"
    assert not any(key.startswith("\ufeff") for key in values)
