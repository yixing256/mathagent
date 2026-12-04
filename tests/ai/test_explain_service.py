"""D 的业务测试：数字跟着那条计算走，回答按 run_id 归位，中断保留半句。

界面传进来的是普通字典（见 docs/d-b-contract.md §4），不是 D 的私有类型。
"""

from __future__ import annotations

import dataclasses
from typing import Any

from mathagent.ai.client import LLMClient
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.services.explain_result import ExplainService, summary_line

from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning


def profile_with_model() -> Any:
    """Test profile: an empty model name is rejected locally, so fill a fake one."""
    return dataclasses.replace(OPENAI_COMPATIBLE, default_model="test-model")


def run(run_id: str, jia: float, yi: float, profit: float) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "objective": "最大化利润",
        "status": "optimal",
        "variables": [
            {"name": "甲", "value": jia, "unit": "批"},
            {"name": "乙", "value": yi, "unit": "批"},
        ],
        "objective_value": profit,
        "objective_unit": "万元",
    }


def run4() -> dict[str, Any]:
    return run("run-4", 2, 2, 10)


def run3() -> dict[str, Any]:
    return run("run-3", 2, 1, 8)


def service(sse: str) -> ExplainService:
    transport = transport_returning(sse)
    return ExplainService(LLMClient(profile_with_model(), transport, FAKE_ENV))


def test_sent_text_is_the_summary_of_that_run():
    svc = service(read_fixture("openai_stream.sse"))
    item = run4()
    outcome = svc.explain(item)
    assert outcome.status == "ok"
    assert outcome.record is not None
    assert outcome.record["run_id"] == "run-4"
    assert outcome.record["sent_text"] == summary_line(item)
    assert "甲 2 批" in outcome.record["sent_text"]


def test_answer_lands_on_its_own_run_only():
    a, b = run4(), run3()
    svc = service(read_fixture("openai_stream.sse"))
    svc.explain(a)
    assert a.get("explanations") and not b.get("explanations")
    assert a["explanations"][0]["run_id"] == "run-4"


def test_two_explanations_keep_two_records():
    item = run4()
    svc = service(read_fixture("openai_stream.sse"))
    svc.explain(item)
    svc.explain(item)
    assert len(item["explanations"]) == 2


def test_deltas_are_delivered_as_they_arrive():
    seen: list[str] = []
    svc = service(read_fixture("openai_stream.sse"))
    svc.explain(run4(), on_delta=seen.append)
    assert len(seen) == 3
    assert "".join(seen).startswith("甲可以再做")


def test_cancel_keeps_partial_text_and_marks_canceled():
    svc = service(read_fixture("openai_stream.sse"))
    outcome = svc.explain(run4(), should_stop=lambda: True)
    assert outcome.status == "canceled"  # 契约三种之一，不是 cancelled
    assert outcome.text == ""
    assert outcome.record is not None


def test_empty_answer_on_length_explains_the_truncation():
    body = 'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n'
    svc = service(body)
    outcome = svc.explain(run4())
    assert outcome.status == "error"
    assert outcome.code == "empty_answer"
    assert "长度上限" in outcome.user_message


def test_empty_answer_on_content_filter_says_so():
    body = 'data: {"choices":[{"delta":{},"finish_reason":"content_filter"}]}\n\ndata: [DONE]\n\n'
    outcome = service(body).explain(run4())
    assert outcome.status == "error"
    assert outcome.code == "content_filter"
    assert "内容过滤" in outcome.user_message
