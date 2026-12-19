"""Exercise the shared production window, including an actual out-of-process solve."""

import json
import os
from pathlib import Path

import pytest
from mathagent import __main__ as entry
from mathagent.ai.secure_store import MemoryStore
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.services import providers
from mathagent.services.project_file import ProjectFile
from mathagent.services.project_store import ProjectStore
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit, QMessageBox
from pytestqt.qtbot import QtBot

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, transport_returning
from tests.contract.test_studio_providers import stream
from tests.ui_smoke.test_sentence_modeling import SENTENCE


def test_shared_workbench(
    qapp: QApplication, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr("mathagent.app.main_window.QSettings", lambda *_: settings)
    windows: list[WorkspaceWindow] = []
    show = WorkspaceWindow.show

    def observe(window: WorkspaceWindow) -> None:
        windows.append(window)
        show(window)

    monkeypatch.setattr(WorkspaceWindow, "show", observe)
    monkeypatch.setattr(entry, "QApplication", lambda _: qapp)
    monkeypatch.setattr(QApplication, "exec", lambda *_: 0)
    assert entry.main() == 0
    (window,) = windows
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window._vm.theme == "dark")
    assert window._vm.mode == "pro" and window._vm.pane == "studio"
    window._layout_buttons["pub"].click()
    window._theme_button.click()
    project = tmp_path / "泵站流量设计"
    project = project.with_suffix(".mathagent")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(project), ""))
    window._project_menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: window._store is not None)
    panel = window._model_view
    assert panel._preview.isHidden()
    window._pump_action.trigger()

    def capture(state: str) -> None:
        destination = os.environ.get("MATHAGENT_WORKSPACE_EVIDENCE")
        if not destination:
            return
        assert qapp.platformName() == "windows"
        for width, height in ((1280, 720), (1920, 1080)):
            window.setFixedSize(width, height)
            if state == "entry":
                qtbot.waitUntil(lambda: panel._preview.rect().contains(panel._plot.geometry()))
                qtbot.mouseMove(panel._plot, panel._plot.rect().center())
            qtbot.wait(80)
            if state == "inspect":
                plot = panel._draft_plot
                assert plot.visibleRegion().boundingRect().contains(plot.rect().center())
                assert plot.visibleRegion().boundingRect().bottom() >= plot.height() - 2
            assert window.isVisible()
            assert window.windowHandle().isExposed()
            pixmap = window.grab()
            assert (pixmap.width(), pixmap.height()) == (width, height)
            assert pixmap.save(str(Path(destination) / f"{state}-{width}x{height}.png"))

    assert panel.model_shape == (0, 0)
    assert not window._run_button.isVisible()
    capture("entry")
    panel._sentence.setPlainText("估算两台泵在功率受限时的最大供水量")
    window._layout_buttons["pro"].click()
    assert panel._sentence.toPlainText() == "估算两台泵在功率受限时的最大供水量"
    assert not window._detail.isVisible()
    destination_name = os.environ.get("MATHAGENT_WORKSPACE_EVIDENCE")
    frames = Path(destination_name) / "motion" if destination_name else None
    if frames is not None:
        frames.mkdir(exist_ok=True)
        window.setFixedSize(1280, 720)
        qtbot.wait(120)
    panel._power_limit.setFocus()
    for step in range(5):
        qtbot.keyClick(panel._power_limit, Qt.Key.Key_Left)
        if frames is not None:
            for frame in range(5):
                qtbot.wait(36)
                assert window.grab().save(str(frames / f"frame-{step * 5 + frame:02d}.png"))
    qtbot.waitUntil(lambda: panel._plot.power == 15)
    assert panel._power_limit.value() == 15
    assert panel.model_shape == (0, 0)
    panel._example.click()
    assert panel.to_request()[0].rhs == (15.0,)
    window._run_button.click()
    results = window._results_view
    qtbot.waitUntil(lambda: results.selected_record is not None, timeout=30000)
    assert results._solution.solve_status == "optimal"
    assert results._solution.objective == pytest.approx(50)
    record = results.selected_record
    revision = panel.revision_id
    assert revision and record.input_snapshot["revision_id"] == revision
    assert ProjectFile.read(project)[0].manifest.current_run_id == record.run_id
    window._layout_buttons["pub"].click()
    assert window._vm.pane == "run" and results.selected_record is record
    capture("result")
    destination = Path(os.environ.get("MATHAGENT_WORKSPACE_EVIDENCE", str(tmp_path)))
    for ext in ("json", "csv", "png"):
        target = destination / f"production-result.{ext}"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_, path=target: (str(path), ""))
        getattr(results, f"_export_{ext}").click()
        qtbot.waitUntil(lambda path=target: path.is_file() and str(path) in results._message.text())
    exported = json.loads((destination / "production-result.json").read_text(encoding="utf-8"))
    assert exported["input_snapshot"]["revision_id"] == revision
    assert exported["solution"]["values"] == {"A泵": 40.0, "B泵": 10.0}
    window._tabs["model"].click()
    film = destination / "edit-motion"
    frame_number = 0

    def record_edit(count: int) -> None:
        nonlocal frame_number
        if not destination_name:
            return
        for _ in range(count):
            assert window.grab().save(str(film / f"frame-{frame_number:02d}.png"))
            frame_number += 1
            qtbot.wait(22)

    if destination_name:
        film.mkdir(exist_ok=True)
        window.setFixedSize(1280, 720)
        qtbot.wait(90)
    table = panel._var_table
    model = table.model()
    cell = model.index(1, 3)
    table.setCurrentIndex(cell)
    record_edit(3)
    window._layout_buttons["pro"].click()
    record_edit(8)
    window._edit_bound.click()
    edit = table.findChild(QLineEdit)
    assert edit is not None
    edit.selectAll()
    qtbot.keyClicks(edit, "12.5")
    qtbot.keyClick(edit, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: panel._dirty and model.data(cell) == "12.5")
    record_edit(10)
    qtbot.waitUntil(lambda: panel._draft_plot._painted_upper == (40, 12.5))
    table.setCurrentIndex(cell)
    assert panel._dirty
    for mode in ("pro", "pub", "pro"):
        window._layout_buttons[mode].click()
        assert window._detail.isVisible() == (mode == "pro")
        assert table.model() is model and table.currentIndex() == cell
        assert panel.to_request()[0].variables[1].upper == 12.5
        assert panel.revision_id == revision and panel._dirty
        assert results.selected_record is record
        assert window._properties[2].text() == "12.5"
        assert window._solved_value.text() == "10.0  m³/h"
        assert panel._draft_plot.isVisible()
        assert panel._draft_plot.upper == (40, 12.5)
        assert panel._draft_plot.last_flow == (40, 10)
    capture("inspect")
    qtbot.waitUntil(
        lambda: window._view_selector._thumb.geometry() == window._layout_buttons["pro"].geometry()
    )
    assert model.setData(cell, "-1")
    window._run_button.click()
    assert panel._error.property("state") == "bad" and panel._error.isVisible()
    assert panel.to_request()[0] is None
    assert not panel._draft_plot.isVisible()
    assert results.selected_record is record
    assert ProjectFile.read(project)[0].manifest.current_run_id == record.run_id
    capture("invalid")
    window._theme_button.click()
    assert window._vm.theme == "dark" and settings.value("mode") == "pro"
    capture("dark")
    assert model.setData(cell, "30")
    limits = panel._con_table.model()
    assert limits.setData(limits.index(0, limits.columnCount() - 1), "20")
    window._run_button.click()
    qtbot.waitUntil(
        lambda: results.selected_record is not None
        and results.selected_record.run_id != record.run_id,
        timeout=30000,
    )
    assert results._solution.values == {"A泵": 40, "B泵": 20}
    assert results._solution.objective == pytest.approx(60)
    assert results.selected_record.input_snapshot["parent_revision_id"] == revision
    second = destination / "pump-20kW.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(second), ""))
    results._export_json.click()
    qtbot.waitUntil(lambda: second.is_file() and str(second) in results._message.text())
    window.close()


def test_workspace_sentence_to_export(
    qapp: QApplication, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    connection = providers.Connection(
        "qwen-anthropic", FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"], "qwen-plus"
    )
    settings.setValue("providers/qwen/preferred", connection.name)
    settings.setValue(f"providers/{connection.name}/address", connection.address)
    vault = MemoryStore({connection.account: FAKE_KEY})
    monkeypatch.setattr(providers, "default_env", lambda: {})
    monkeypatch.setattr(providers, "KeyringStore", lambda: vault)
    client = providers.open_client
    transport = transport_returning(stream(json.dumps({"question": "需要整数决策"}), "anthropic"))
    monkeypatch.setattr(
        providers, "open_client", lambda profile, env: client(profile, env, transport)
    )
    window = WorkspaceWindow(settings=settings)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window._vm.theme == "dark")
    project = ProjectStore.create(tmp_path / "输水调度", "输水调度")
    window._use_project(project, "输水调度", 0)
    window._tabs["model"].click()
    window._picker.populate()
    next(a for a in window._picker.actions() if a.text().startswith("qwen-plus")).trigger()
    assert window._studio.connection == connection
    panel = window._model_view
    assert panel.isVisible() and not window._run_button.isEnabled()
    panel._sentence.setPlainText("用整数规划决定车辆数量")
    panel._generate.click()
    qtbot.waitUntil(lambda: "整数决策" in panel._feedback.text())
    assert not project.run_ids and panel.model_shape == (0, 0)
    source = """kind = "linear"
names = ["东线", "西线"]
lower = [0, 0]
direction = "max"
objective = [5, 4]
matrix = [[1, 2], [3, 1]]
sense = ["<=", "<="]
rhs = [11, 13]"""
    calls = []
    transport = transport_returning(stream(json.dumps({"model": source}), "anthropic"), calls=calls)
    panel._sentence.setPlainText(SENTENCE)
    panel._generate.click()
    window._tabs["dynamics"].click()
    results = window._results_view
    qtbot.waitUntil(lambda: results.selected_record is not None, timeout=30000)
    assert window._vm.pane == "dynamics"
    window._tabs["run"].click()
    record = results.selected_record
    assert len(calls) == 1 and json.loads(calls[0]["body"])["model"] == "qwen-plus"
    assert record.input_snapshot["sentence"] == SENTENCE
    assert record.input_snapshot["revision_id"] == panel.revision_id
    assert results.selected_run_id == project.manifest.current_run_id == record.run_id
    assert results._solution.values == pytest.approx({"东线": 3, "西线": 4})
    assert results._solution.objective == pytest.approx(31)
    assert results._solution.solve_status == "optimal"
    for suffix in ("json", "csv", "png"):
        target = tmp_path / f"result.{suffix}"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_, p=target: (str(p), ""))
        getattr(results, f"_export_{suffix}").click()
        qtbot.waitUntil(lambda p=target: p.is_file() and str(p) in results._message.text())
        assert target.stat().st_size > 0
    data = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert data["run_id"] == record.run_id
    assert data["solution"]["objective"] == pytest.approx(31)
    assert data["input_snapshot"]["revision_id"] == panel.revision_id
