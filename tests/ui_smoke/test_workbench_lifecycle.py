"""Exercise the visible controls together with real project and worker boundaries."""

import tomllib

import pytest
from mathagent.app.views.navigation import Chevron
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.services.documents import fields_source, undo_source
from mathagent.services.project_file import ProjectFile
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox


@pytest.fixture
def desk(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    window = WorkspaceWindow(
        settings=QSettings(str(tmp_path / "w.ini"), QSettings.Format.IniFormat)
    )
    qtbot.addWidget(window)
    window.resize(1280, 720)
    window.show()
    qtbot.waitUntil(lambda: window._vm.theme == "dark")
    return window


def test_menu_history_is_icon_only_and_keeps_shortcuts(desk, qtbot):
    bar = desk.menuBar()
    left, right = bar.cornerWidget(Qt.Corner.TopLeftCorner).findChildren(Chevron)
    assert bar.actions()[0].text() == "工程"
    assert left.accessibleName() == "后退" and right.accessibleName() == "前进"
    assert left.width() >= 28 and left.height() >= 28
    assert not left.isEnabled() and not right.isEnabled()
    desk._switch_pane("guide")
    desk._switch_pane("templates")
    left.click()
    assert desk._vm.pane == "guide"
    right.click()
    assert desk._vm.pane == "templates"
    desk.activateWindow()
    qtbot.waitUntil(desk.isActiveWindow)
    qtbot.keyClick(desk, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert desk._vm.pane == "guide"
    qtbot.keyClick(desk, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
    assert desk._vm.pane == "templates"
    desk._switch_pane("providers")
    assert isinstance(desk._providers.cancel, Chevron)
    desk._providers.cancel.click()
    assert desk._vm.pane == "templates"
    desk._switch_pane("import")
    assert not right.isEnabled()


def test_no_cross_model_undo_and_reopen_home(desk, qtbot, tmp_path):
    studio, docs = desk._studio, desk.docs
    studio.load("one", "test")
    studio.load("two", "test")
    qtbot.wait(20)
    second = docs.book.current
    assert studio.title.text() == "模型 2"
    studio.editor.undo()
    assert studio.editor.toPlainText() == second.source == "two"
    studio.editor.insertPlainText("x")
    studio.editor.undo()
    assert second.source == "two"
    docs.select(docs.book.models[0].key)
    studio.editor.undo()
    assert studio.editor.toPlainText() == "one"
    while docs.index > 0:
        docs.travel(-1)
    assert not docs.book.active and studio.pages.currentWidget() == studio.blank
    path = tmp_path / "home.mathagent"
    docs.write(path)
    qtbot.waitUntil(lambda: not docs.jobs.is_busy)
    _, reopened = ProjectFile.read(path)
    assert not reopened.active and [m.source for m in reopened.models] == ["one", "two"]


def test_close_after_save_and_abort_on_cancel(desk, qtbot, tmp_path, monkeypatch):
    desk._studio.load("example", "model")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Save)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: ("", ""))
    desk.close()
    assert desk.isVisible() and desk.docs.dirty
    path = tmp_path / "saved.mathagent"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(path), ""))
    desk.close()
    qtbot.waitUntil(lambda: not desk.isVisible())
    assert ProjectFile.read(path)[1].current.source == "example"


def test_project_run_discard_and_preview_with_real_worker(desk, qtbot, tmp_path):
    studio, docs = desk._studio, desk.docs
    studio.create_model("dynamic")
    first = docs.book.current
    studio.create_model("linear")
    second = docs.book.current
    originals = [first.source, second.source]
    path = tmp_path / "two.mathagent"
    docs.write(path)
    qtbot.waitUntil(lambda: not docs.jobs.is_busy)
    docs.select(first.key)
    studio.editor.appendPlainText("# unsaved A")
    docs.select(second.key)
    studio.editor.appendPlainText("# run B")
    submitted = second.source
    studio.run(True)
    qtbot.waitUntil(lambda: len(docs.history) == 1, timeout=20000)
    assert docs.dirty
    rid = docs.history[0][1]
    desk._switch_pane("run")
    docs.preview(rid)
    qtbot.waitUntil(lambda: desk._results_view.selected_record is not None)
    assert desk._results_view._history.isHidden()
    assert second.name in desk._results_view.preview_caption.text()
    assert docs.tree.currentItem().parent().text(0) == second.name
    assert second.source == submitted and "unsaved A" in first.source
    desk.close()
    qtbot.waitUntil(lambda: not desk.isVisible())
    store, book = ProjectFile.read(path)
    assert [m.source for m in book.models] == originals
    record = store.load_run(rid)
    assert record.solution and record.input_snapshot["draft"] == submitted
    assert record.input_snapshot["model_id"] == second.key


def test_undo_trial_preserves_rename_and_later_target(desk):
    desk._studio.create_model("dynamic")
    docs = desk.docs
    m = docs.book.current
    old = tomllib.loads(m.source)
    trial = {**old, "parameters": [3.2, 0.5, 0.2]}
    docs.apply_trial(fields_source(trial))
    docs.book.rename(m.key, "A")
    m.edit(fields_source({**trial, "target": 2.5}) + "# keep this line")
    docs.rollback()
    assert m.name == "A" and tomllib.loads(m.source) == {**old, "target": 2.5}
    assert "# keep this line" in m.source
    assert undo_source("a=1", "a=2", "a=3") is None
    assert undo_source("a=1", "a=2", "broken") is None


def test_simulation_follows_the_submitted_revision_only(desk, qtbot, tmp_path):
    studio, docs = desk._studio, desk.docs
    studio.create_model("dynamic")
    first = docs.book.current
    docs.write(tmp_path / "sync.mathagent")
    qtbot.waitUntil(lambda: not docs.jobs.is_busy)
    studio.run(True)
    qtbot.waitUntil(lambda: len(docs.history) == 1, timeout=20000)
    desk._switch_pane("dynamics")
    response = desk._dynamics.response
    assert response is not None and response is studio.response.response
    desk._switch_pane("studio")
    studio.create_model("dynamic")
    second = docs.book.current
    assert second.key != first.key
    desk._switch_pane("dynamics")
    assert desk._dynamics.response is None
    desk._dynamics.run.click()
    qtbot.waitUntil(lambda: len(docs.history) == 2, timeout=20000)
    desk._switch_pane("studio")
    assert studio.response.response is desk._dynamics.response is not None
    docs.select(first.key)
    assert studio.response.response is response
    studio.editor.appendPlainText("# new revision")
    desk._switch_pane("dynamics")
    assert desk._dynamics.response is None
    assert len(docs.history) == 2
