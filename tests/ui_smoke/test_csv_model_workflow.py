"""从文件选择、列映射、表单到 E 计算的回归。"""

from __future__ import annotations

from pathlib import Path

from mathagent.app.views.import_view import ImportView
from mathagent.app.views.model_view import ModelView
from mathagent.services.model_templates.production import (
    ROLE_HOURS,
    ROLE_MAX_BATCHES,
    ROLE_PRODUCT,
    ROLE_PROFIT,
)
from mathagent.services.solve_service import run_solve
from pytestqt.qtbot import QtBot


def test_mapped_gbk_and_reordered_products_reach_solver(qtbot: QtBot, tmp_path: Path) -> None:
    path = tmp_path / "车间 甲组.csv"
    path.write_text("容量;时间;名称;利润\n3;1;乙;2\n2;1;甲;3\n1;1;丙;1", encoding="gbk")
    view, model = ImportView(), ModelView()
    qtbot.addWidget(view)
    qtbot.addWidget(model)
    view.modelReady.connect(model.set_imported_model)
    view._encoding.setCurrentIndex(1)
    view._delimiter.setCurrentIndex(2)
    with qtbot.waitSignal(view._bridge.resultReady):
        view.set_file(path)
    for role, name in (
        (ROLE_PRODUCT, "名称"),
        (ROLE_PROFIT, "利润"),
        (ROLE_HOURS, "时间"),
        (ROLE_MAX_BATCHES, "容量"),
    ):
        view._columns[role].setCurrentText(name)
    with qtbot.waitSignal(view.modelReady):
        view._run(check_all=True)
    model._machine.setText("3")
    request, error = model.to_request()
    assert request is not None, error
    assert [v.id for v in request.variables] == ["乙", "甲", "丙"]
    assert request.objective_unit == "万元" and request.constraints[0].unit == "机时"
    solution = run_solve(request)
    assert solution.values == {"乙": 1.0, "甲": 2.0, "丙": 0.0} and solution.objective == 8
    model._variables.setData(model._variables.index(1, 4), "")
    assert model.to_request()[0] is None


def test_bad_ninth_row_is_reported_before_model_replacement(qtbot: QtBot) -> None:
    view = ImportView()
    qtbot.addWidget(view)
    rows = ["产品,每批利润,每批机时,订单上限"] + [f"产品{i},1,1,2" for i in range(8)]
    view._text.setPlainText("\n".join([*rows, "坏行,,1,2"]))
    accepted = []
    view.modelReady.connect(accepted.append)
    with qtbot.waitSignal(view._bridge.resultReady):
        view._run(check_all=False)
    assert view._preview.rowCount() == 8 and not accepted
    with qtbot.waitSignal(view._bridge.resultReady):
        view._run(check_all=True)
    assert not accepted and "第 9 行" in view._message.text()
    view._policy.setCurrentIndex(1)
    with qtbot.waitSignal(view.modelReady):
        view._run(check_all=True)
    assert len(accepted[0].variables) == 8 and "跳过 1" in view._message.text()


def test_saved_example_restores_every_row_and_constant(qtbot: QtBot) -> None:
    from dataclasses import replace

    from mathagent.services.project_store import ProjectStore
    from scripts.generate_a_examples import EXAMPLE_PROJECT_DIR, OPTIMAL_RUN_ID

    widget = ModelView()
    qtbot.addWidget(widget)
    model = ProjectStore.open(EXAMPLE_PROJECT_DIR).load_problem(OPTIMAL_RUN_ID)
    assert widget.set_saved_model(replace(model, constant=7.0))
    request, error = widget.to_request()
    assert request is not None, error
    assert len(request.constraints) == 3 and run_solve(request).objective == 17.0
    widget._machine.setText("3")
    edited, error = widget.to_request()
    assert edited is not None, error
    assert run_solve(edited).objective == 15.0
