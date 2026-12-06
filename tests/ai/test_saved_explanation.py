"""解释预览、选中运行和工程重开使用同一个 run_id。"""

from __future__ import annotations

from pathlib import Path

import pytest
from mathagent.ai.client import LLMClient
from mathagent.core.fit_types import CurveFitProblem
from mathagent.core.lp_types import Metrics, SolveStatus, Variable
from mathagent.core.mip_types import Incumbent, MixedIntegerProblem, MixedIntegerSolution
from mathagent.core.nonlinear_types import NonlinearProblem
from mathagent.services.api import ExplainService, run_from_record, summary_line
from mathagent.services.project_store import ProjectStore
from mathagent.solvers import solve
from scripts.generate_a_examples import CANCELED_RUN_ID, OPTIMAL_RUN_ID, generate_examples

from tests.ai.test_explain_service import profile_with_model
from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning
from tests.services.helpers import profit_case


def test_preview_remains_bound_to_selected_run(tmp_path: Path) -> None:
    store = generate_examples(tmp_path / "甲队")
    calls: list[dict] = []
    transport = transport_returning(read_fixture("openai_stream.sse"), calls=calls)
    service = ExplainService(LLMClient(profile_with_model(), transport, FAKE_ENV))
    preview = service.build_request(run_from_record(store.load_run(OPTIMAL_RUN_ID)))
    outcome = service.explain_saved_run(store, CANCELED_RUN_ID, preview)
    assert outcome.code == "invalid_request" and calls == []
    assert store.load_run(CANCELED_RUN_ID).explanations == ()

    store.set_current_run(CANCELED_RUN_ID)
    outcome = service.explain_saved_run(store, OPTIMAL_RUN_ID, preview)
    assert outcome.status == "ok"
    reopened = ProjectStore.open(store.directory)
    assert reopened.manifest.current_run_id == CANCELED_RUN_ID
    assert reopened.load_run(CANCELED_RUN_ID).explanations == ()
    assert reopened.load_run(OPTIMAL_RUN_ID).explanations == (outcome.record,)
    assert "10万元" in preview.messages[0].text and "机时" in preview.messages[0].text


@pytest.mark.parametrize("cancel", [False, True])
def test_failed_and_canceled_explanations_survive_reopen(tmp_path: Path, cancel: bool) -> None:
    store = generate_examples(tmp_path / "工程")
    transport = transport_returning("", status=401)
    service = ExplainService(LLMClient(profile_with_model(), transport, FAKE_ENV))
    outcome = service.explain_saved_run(store, CANCELED_RUN_ID, should_stop=lambda: cancel)
    assert outcome.status == ("canceled" if cancel else "error")
    assert outcome.record is not None and "计算已取消" in outcome.record["sent_text"]
    assert "目标值为" not in outcome.record["sent_text"]
    assert ProjectStore.open(store.directory).load_run(CANCELED_RUN_ID).explanations == (
        outcome.record,
    )


def test_family_specific_results_after_persistence(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "扩展", name="内核结果")
    model = MixedIntegerProblem(profit_case().problem, integer_ids=("甲",))
    stored = store.save_run(
        model,
        MixedIntegerSolution(
            SolveStatus.LIMIT_REACHED,
            Metrics(),
            objective_unit="万元",
            incumbent=Incumbent({"甲": 1, "乙": 2}, 7),
            dual_bound=9,
        ),
        task_id="mip",
    )
    line = summary_line(run_from_record(stored))
    assert "最优性尚未证明" in line and "7万元" in line and "甲 1 批" in line
    assert "目标界 9" in line

    fit = CurveFitProblem(x=[0, 0, 0, 0], y=[1, 2, 3, 4])
    fitted = summary_line(run_from_record(store.save_run(fit, solve(fit), task_id="fit")))
    assert "拟合样本数据" in fitted and "秩亏" in fitted and "c0" in fitted
    assert "残差平方和" in fitted and "4 个样本中的前 3 个" in fitted

    nlp = NonlinearProblem((Variable("甲", "批"),), [0.5], "(甲-1)**2")
    converged = summary_line(run_from_record(store.save_run(nlp, solve(nlp), task_id="nlp")))
    assert "局部一阶收敛" in converged and "一阶驻点误差" in converged
