"""Exercise the workbench with persisted history, real workers and Qt exports."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest
from mathagent.app.services_bridge import SolveBridge
from mathagent.app.views.results_view import ResultsView
from mathagent.core.contracts import TaskState
from mathagent.services.project_store import ProjectStore
from mathagent.services.solve_service import production_request
from mathagent.services.tasks import TaskManager
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog
from pytestqt.qtbot import QtBot

from tests.services.helpers import profit_case


def test_selected_run_exports_csv_json_and_original_png(
    qtbot: QtBot, tmp_path: Path, monkeypatch
) -> None:
    store = ProjectStore.create(tmp_path / "project", "历史")
    first = profit_case(12.34567890123456)
    second = profit_case(20.0)
    store.save_run(first.problem, first.solution, task_id="task-one", run_id="one")
    second.solution.values["甲"] = 0.25
    store.save_run(second.problem, second.solution, task_id="task-two", run_id="two")
    view = ResultsView()
    qtbot.addWidget(view)
    view.show()
    view.set_project(store)
    qtbot.waitUntil(lambda: view.selected_run_id == "two")
    view._history.setCurrentText("one")
    qtbot.waitUntil(lambda: view.selected_run_id == "one")

    csv_path = tmp_path / "first.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(csv_path), ""))
    view.export_csv()
    qtbot.waitUntil(csv_path.is_file)
    with csv_path.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    assert any(row["item"] == "run_id" and row["value"] == "one" for row in rows)
    assert any(
        row["item"] == "objective" and row["value"] == str(first.solution.objective) for row in rows
    )

    json_path = tmp_path / "first.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(json_path), ""))
    view.export_json()
    qtbot.waitUntil(json_path.is_file)
    assert json_path.read_bytes() == store.run_path("one").read_bytes()

    image = view.chart.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
    png_path = tmp_path / "first.png"

    def switch_during_dialog(*args):
        view._history.setCurrentText("two")
        qtbot.waitUntil(lambda: view.selected_run_id == "two")
        return str(png_path), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", switch_during_dialog)
    view.export_png()
    qtbot.waitUntil(png_path.is_file)
    assert QImage(str(png_path)).convertToFormat(QImage.Format.Format_ARGB32) == image
    assert view.selected_run_id == "two"


@pytest.mark.parametrize("closing", [False, True])
def test_cancel_reaps_worker_and_persists_without_publishing_result(
    qtbot: QtBot, tmp_path: Path, closing: bool
) -> None:
    store = ProjectStore.create(tmp_path / "project", "取消")
    case = profit_case()
    store.save_run(case.problem, case.solution, task_id="previous", run_id="previous")
    worker = TaskManager(
        worker_command=(sys.executable, "-c", "import time; time.sleep(60)"),
        stop_grace_seconds=0.05,
    )
    bridge = SolveBridge(manager=worker)
    results: list[str] = []
    bridge.resultReady.connect(lambda task_id, solution: results.append(task_id))
    task_id = bridge.submit(production_request(), run_id="stopped", store=store)
    try:
        qtbot.waitUntil(lambda: worker._controls[task_id].process is not None)
        child = worker._controls[task_id].process
        assert child is not None
        if closing:
            bridge.shutdown()
        else:
            with qtbot.waitSignal(bridge.settled, timeout=10000):
                assert bridge.cancel()
        assert not results
        assert child.poll() is not None
        assert store.load_run("stopped").status == TaskState.CANCELED.value
        assert store.manifest.current_run_id == "previous"
    finally:
        bridge.shutdown()
