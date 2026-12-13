"""Exercise the production window with an offline provider and real solver worker."""

import json
import os
from pathlib import Path

import pytest
from mathagent.__main__ import configure_application
from mathagent.ai.profiles import OPENAI_COMPATIBLE
from mathagent.app.main_window import MainWindow
from mathagent.services.project_store import ProjectStore
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog
from pytestqt.qtbot import QtBot

from tests.contract.test_modeling_actions import install_client, tool_response

SENTENCE = (
    "两条输水线可连续调流，东线和西线每单位分别节水5吨和4吨。"
    "两线每单位分别耗电1和2度、占泵时3和1小时，共有11度电、13泵时，流量非负，怎样节水最多？"
)


def test_empty_project_to_export(
    qapp: QApplication, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = Path(os.environ.get("MATHAGENT_A_EVIDENCE", str(tmp_path)))
    base.mkdir(parents=True, exist_ok=True)
    configure_application(qapp)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("gate/skip", True)
    settings.setValue("mode", "pub")
    window = MainWindow(settings=settings)
    qtbot.addWidget(window)
    window.show()
    panel = window._model_view

    def capture(state: str) -> None:
        if "MATHAGENT_A_EVIDENCE" in os.environ:
            for width, height in ((1280, 720), (1920, 1080)):
                window.setFixedSize(width, height)
                qapp.processEvents()
                shot = window.grab()
                assert (window.width(), window.height()) == (width, height)
                assert (shot.width(), shot.height()) == (width, height)
                assert shot.save(str(base / f"{state}-{width}x{height}.png"))

    qtbot.waitUntil(lambda: window._vm.mode == "pub")
    directory = base / "输水调度"
    directory.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(directory))
    window._project_menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: window._store is not None)
    project = ProjectStore.open(directory)
    assert panel.model_shape == (0, 0) and not window._run_button.isEnabled()
    capture("empty")
    install_client(
        monkeypatch,
        OPENAI_COMPATIBLE,
        "deepseek-flash",
        tool_response("decline_model", {"reason": "该问题要求整数决策"}),
    )
    panel._sentence.setPlainText("用整数规划决定车辆数量")
    panel._generate.click()
    qtbot.waitUntil(lambda: "整数决策" in panel._feedback.text())
    assert not project.run_ids and panel.model_shape == (0, 0)
    capture("refusal")
    action = {
        "variables": [{"id": v, "lower": 0, "upper": None} for v in ("东线", "西线")],
        "constraints": [
            {
                "id": "电量",
                "unit": "度",
                "coefficients": {"东线": 1, "西线": 2},
                "sense": "<=",
                "rhs": 11,
            },
            {
                "id": "泵时",
                "unit": "小时",
                "coefficients": {"东线": 3, "西线": 1},
                "sense": "<=",
                "rhs": 13,
            },
        ],
        "objective": {"direction": "max", "unit": "吨", "coefficients": {"东线": 5, "西线": 4}},
    }
    calls = install_client(
        monkeypatch, OPENAI_COMPATIBLE, "deepseek-flash", tool_response("make_linear_model", action)
    )
    panel._sentence.setPlainText(SENTENCE)
    panel._generate.click()
    results = window._results_view
    qtbot.waitUntil(lambda: results.selected_record is not None, timeout=30000)
    record = results.selected_record
    assert record is not None and record.input_snapshot is not None
    assert len(calls) == 1 and record.input_snapshot["sentence"] == SENTENCE
    assert record.input_snapshot["revision_id"] == panel.revision_id
    assert results.selected_run_id == project.manifest.current_run_id == record.run_id
    assert results._solution.values == pytest.approx({"东线": 3, "西线": 4})
    assert results._solution.objective == pytest.approx(31)
    assert results._solution.solve_status == "optimal"
    capture("result")

    def verify_export(suffix: str) -> None:
        path = base / f"result.{suffix}"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
        getattr(results, f"_export_{suffix}").click()
        qtbot.waitUntil(lambda: path.is_file() and path.stat().st_size > 0)
        qtbot.waitUntil(lambda: str(path) in results._message.text())

    for suffix in ("json", "csv", "png"):
        verify_export(suffix)
    exported = json.loads((base / "result.json").read_text(encoding="utf-8"))
    assert exported["run_id"] == record.run_id
    assert exported["solution"]["objective"] == pytest.approx(31)
    assert exported["input_snapshot"]["revision_id"] == panel.revision_id
    window.close()
