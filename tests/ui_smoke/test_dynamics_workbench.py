"""Drive the production workbench, real simulation worker, history and exporters."""

import csv
import json
import math
import os
from pathlib import Path

import pytest
from mathagent import __main__ as entry
from mathagent.ai.secure_store import MemoryStore
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.core.dynamic_types import TimeResponse
from mathagent.services import providers
from mathagent.services.project_file import ProjectFile
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QStyle
from pytestqt.qtbot import QtBot

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, transport_returning
from tests.contract.test_dynamic_modeling import DOCUMENT, SENTENCE
from tests.contract.test_studio_providers import stream


@pytest.fixture
def workbench(
    qapp: QApplication, qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> WorkspaceWindow:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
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
    window._layout_buttons["pub"].click()
    window._theme_button.click()
    project = tmp_path / "温控实验"
    project = project.with_suffix(".mathagent")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(project), ""))
    window._project_menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: window._store is not None)
    window._tabs["dynamics"].click()
    assert window._dynamics.isVisible() and window._dynamics.model is None
    assert not window._store.run_ids
    return window


def _capture(window: WorkspaceWindow, qtbot: QtBot, state: str) -> None:
    directory = os.environ.get("MATHAGENT_DYNAMICS_EVIDENCE")
    if not directory:
        return
    assert QApplication.platformName() == "windows"
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    for width, height in ((1280, 720), (1920, 1080)):
        window.setFixedSize(width, height)
        qtbot.waitUntil(lambda: window.isVisible() and window.windowHandle().isExposed())
        qtbot.mouseMove(window.menuBar(), window.menuBar().rect().center())
        qtbot.wait(600)
        assert (window.width(), window.height()) == (width, height)
        pixmap = window.grab()
        assert pixmap.deviceIndependentSize() == window.size()
        if pixmap.devicePixelRatio() != 1:
            pixmap = pixmap.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
        assert (pixmap.width(), pixmap.height()) == (width, height)
        assert pixmap.save(str(destination / f"{state}-{width}x{height}.png"))


def _wait_for_run(window: WorkspaceWindow, qtbot: QtBot, count: int) -> TimeResponse:
    view = window._dynamics
    results = window._results_view
    qtbot.waitUntil(
        lambda: results._history.count() == count
        and results.selected_record is not None
        and results.selected_record.input_snapshot["revision_id"] == view.snapshot["revision_id"],
        timeout=45000,
    )
    record = results.selected_record
    assert record.status == "succeeded", record.error
    assert record.input_snapshot["revision_id"] == view.snapshot["revision_id"]
    assert record.problem["model"] == view.current_model().document()
    assert ProjectFile.read(window._store.directory)[0].manifest.current_run_id == record.run_id
    assert view.response is not None and view.response == results._solution == view.chart.response
    return view.response


def _export(
    window: WorkspaceWindow,
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    name: str,
) -> None:
    destination = Path(os.environ.get("MATHAGENT_DYNAMICS_EVIDENCE", str(tmp_path)))
    window._dynamics.history.click()
    results = window._results_view
    qtbot.waitUntil(lambda: results._response_chart.isVisible() and results._export_png.isEnabled())
    if name == "offline":
        _capture(window, qtbot, "history")
    for suffix in ("json", "csv", "png"):
        path = destination / f"{name}.{suffix}"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_, p=path: (str(p), ""))
        getattr(results, f"_export_{suffix}").click()
        qtbot.waitUntil(lambda p=path: p.is_file() and str(p) in results._message.text())
    record = results.selected_record
    revision = window._dynamics.snapshot["revision_id"]
    response = window._dynamics.response
    payload = json.loads((destination / f"{name}.json").read_text(encoding="utf-8"))
    assert payload["run_id"] == record.run_id
    assert payload["input_snapshot"]["revision_id"] == revision
    assert payload["solution"]["response"] == response.document()
    with (destination / f"{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(response.time)
    for index, row in enumerate(rows):
        assert row["run_id"] == record.run_id and row["revision_id"] == revision
        assert float(row["time_s"]) == response.time[index]
        assert float(row["target"]) == response.target
        assert float(row["output"]) == response.output[index]
        assert float(row["control"]) == response.control[index]
    image = QImage(str(destination / f"{name}.png"))
    assert not image.isNull() and image.width() > 250 and image.height() > 200
    window._tabs["dynamics"].click()


def test_tune_and_compare_controllers(
    workbench: WorkspaceWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = workbench
    view = window._dynamics
    assert not view.replay_button.isEnabled() and not view.replay_slider.isEnabled()
    _capture(window, qtbot, "blank")

    def confirm_plant() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QDialog)
        dialog.accept()

    QTimer.singleShot(0, confirm_plant)
    view.new_plant.click()
    assert view.current_model().mode == "pid"
    view.run.click()
    baseline = _wait_for_run(window, qtbot, 1)
    view.pin.click()
    initial_revision = view.snapshot["revision_id"]
    view.params.setText("2.4, 0.08, 0")
    assert not view._replay_timer.isActive() and view.flow._sample is None
    for pane in ("studio", "import", "model", "run", "ai"):
        window._tabs[pane].click()
        assert window._tabs["dynamics"].isVisible()
    window._tabs["dynamics"].click()
    assert view.baseline == baseline and view.params.text() == "2.4, 0.08, 0"
    for mode in ("pro", "pub"):
        window._layout_buttons[mode].click()
        assert window._vm.mode == mode
        assert view.snapshot["revision_id"] == initial_revision
        assert view.current_model().parameters == (2.4, 0.08, 0)
        assert view.baseline == baseline
    view.run.click()
    tuned = _wait_for_run(window, qtbot, 2)
    assert tuned.output != baseline.output and view.chart.baseline == baseline
    assert view.snapshot["parent_revision_id"] == initial_revision
    assert view.snapshot["revision_id"] != initial_revision
    if not view.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
        assert not view._replay_timer.isActive()
        view.replay_button.click()
    assert view._replay_timer.isActive()
    first_sample = view.chart.playhead_index
    assert first_sample is not None
    qtbot.waitUntil(lambda: view.replay_slider.value() > first_sample)
    view.replay_button.click()
    paused_sample = view.chart.playhead_index
    qtbot.wait(120)
    assert view.chart.playhead_index == paused_sample
    slider = view.replay_slider
    slider.setValue(0)
    start = QPoint(8, slider.height() // 2)
    end = QPoint(slider.width() // 3, start.y())
    qtbot.mousePress(slider, Qt.MouseButton.LeftButton, pos=start)
    assert slider.isSliderDown()
    qtbot.mouseMove(slider, pos=end)
    qtbot.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=end)
    assert 0.28 < slider.value() / slider.maximum() < 0.36
    assert view.chart.playhead_index == slider.value()
    midpoint = len(tuned.time) // 2
    view.replay_slider.setValue(midpoint)
    assert view.chart.playhead_index == midpoint
    assert view.replay_readout.text() == f"t = {tuned.time[midpoint]:.4g} s"
    assert view.flow._sample == (tuned.control[midpoint], tuned.output[midpoint])
    view.replay_button.click()
    qtbot.waitUntil(lambda: view.replay_slider.value() > midpoint)
    assert view.chart.playhead_index is not None and view.chart.playhead_index > midpoint
    _capture(window, qtbot, "pid")
    view.replay_slider.setValue(15)
    assert not view._replay_timer.isActive()
    window._theme_button.click()
    _capture(window, qtbot, "pid-dark")
    assert view.chart.playhead_index == 15
    assert view.flow._sample == (tuned.control[15], tuned.output[15])
    window._theme_button.click()
    view.replay_slider.setValue(len(tuned.time) - 2)
    view.replay_button.click()
    qtbot.waitUntil(lambda: not view._replay_timer.isActive(), timeout=2000)
    assert view.chart.playhead_index == len(tuned.time) - 1
    view.replay_button.click()
    assert view.chart.playhead_index == 0
    _export(window, qtbot, monkeypatch, tmp_path, "pid")
    assert not view._replay_timer.isActive()

    dt = view.dt.text()
    view.dt.setText("0")
    view.run.click()
    qtbot.waitUntil(lambda: "采样" in view.feedback.text() or "周期" in view.feedback.text())
    assert not window._bridge.is_busy and len(window._store.run_ids) == 2
    assert window._results_view._solution == tuned
    assert view.flow._sample is None and not view._replay_timer.isActive()
    _capture(window, qtbot, "invalid")
    view.dt.setText(dt)
    window._layout_buttons["pro"].click()
    view.mode.setCurrentIndex(view.mode.findData("lqr"))
    view.params.setText("6, 0.2")
    view.run.click()
    lqr = _wait_for_run(window, qtbot, 3)
    assert len(lqr.gain) == 1 and lqr.gain[0] > 0
    _capture(window, qtbot, "pro-lqr")
    _export(window, qtbot, monkeypatch, tmp_path, "pro-lqr")

    view.mode.setCurrentIndex(view.mode.findData("train"))
    view.run.click()
    trained = _wait_for_run(window, qtbot, 4)
    scores = trained.scores
    assert scores["train_seed"] != scores["validation_seed"]
    assert scores["train_cost"] < scores["train_before"]
    assert scores["validation_cost"] < scores["validation_before"]
    _capture(window, qtbot, "train")
    _export(window, qtbot, monkeypatch, tmp_path, "train")


def test_sentence_to_response_offline(
    workbench: WorkspaceWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    window = workbench
    view = window._dynamics
    calls = []
    source = 'kind = "dynamic"\n' + "\n".join(
        f"{key} = {json.dumps(value)}" for key, value in DOCUMENT.items()
    )
    transport = transport_returning(stream(json.dumps({"model": source})), calls=calls)
    connection = providers.Connection(
        "qwen", FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"], "qwen-plus"
    )
    vault = MemoryStore({connection.account: FAKE_KEY})
    monkeypatch.setattr(providers, "default_env", lambda: {})
    monkeypatch.setattr(providers, "KeyringStore", lambda: vault)
    client = providers.open_client
    monkeypatch.setattr(
        providers, "open_client", lambda profile, env: client(profile, env, transport)
    )
    window._use_connection(connection)
    view.prompt.setText(SENTENCE)
    view.propose.click()
    result = _wait_for_run(window, qtbot, 1)
    assert len(calls) == 1
    assert json.loads(calls[0]["body"])["model"] == "qwen-plus"
    assert SENTENCE in json.dumps(json.loads(calls[0]["body"]), ensure_ascii=False)
    assert view.snapshot["sentence"] == SENTENCE and view.current_model().document() == DOCUMENT
    assert result.output[-1] == pytest.approx(0.4 + 1.125 * (1 - math.exp(-6)))
    _capture(window, qtbot, "offline")
    _export(window, qtbot, monkeypatch, tmp_path, "offline")
