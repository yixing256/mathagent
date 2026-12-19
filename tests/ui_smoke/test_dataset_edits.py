import pytest
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.services.project_file import ProjectFile
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox


@pytest.fixture
def workspace(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    settings = QSettings(str(tmp_path / "data.ini"), QSettings.Format.IniFormat)
    window = WorkspaceWindow(settings=settings)
    qtbot.addWidget(window)
    window.resize(1280, 720)
    window.show()
    path = tmp_path / "数据.mathagent"
    window.docs.open(path, create=True)
    qtbot.waitUntil(lambda: not window.docs.jobs.is_busy)
    window._switch_pane("import")
    qtbot.waitUntil(lambda: window.data_view.isVisible())
    return window, path


def test_ctrl_s_persists_uncommitted_cell_and_preview(workspace, qtbot):
    window, path = workspace
    d = window.data_view
    d.manual()
    d.grid.setFocus()
    cell = d._preview.index(0, 1)
    d.grid.setCurrentIndex(cell)
    d.grid.edit(cell)
    qtbot.waitUntil(lambda: isinstance(QApplication.focusWidget(), QLineEdit))
    editor = QApplication.focusWidget()
    qtbot.keyClicks(editor, "12.75")
    qtbot.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: not d.jobs.is_busy and not window.docs.jobs.is_busy)
    saved = ProjectFile.read(path)[1].datasets
    assert len(saved) == 1 and saved[0].rows[0][1] == "12.75"
    assert len(saved[0].rows) == 1
    assert not d.modified and not window.docs.dirty
    d.start("time,value\n0,5\n1,3")
    qtbot.waitUntil(lambda: d.pending)
    window.docs.save()
    qtbot.waitUntil(lambda: not window.docs.jobs.is_busy)
    assert ProjectFile.read(path)[1].datasets == saved
    d.edit(1, 0, "14")
    window.docs.save()
    qtbot.waitUntil(lambda: not d.jobs.is_busy and not window.docs.jobs.is_busy)
    saved = ProjectFile.read(path)[1].datasets
    assert len(saved) == 2 and saved[1].rows[1] == ("14", "3")


def test_replace_or_cancel_preserves_pending_data(workspace, qtbot, monkeypatch):
    window, _ = workspace
    d = window.data_view
    d.manual()
    d.edit(0, 1, "24")
    qtbot.waitUntil(lambda: d.modified)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Cancel)
    assert not window.docs.keep()
    d.start("a,b\n1,2")
    d.abort()
    assert d.modified and d._preview.table.rows[0][1] == "24"
    assert not window.docs.book.datasets
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Save)
    d.manual()
    assert window.docs.book.datasets[0].rows[0][1] == "24"
    assert not d.modified and window.docs.dirty
    d.add_row()
    qtbot.waitUntil(lambda: d.modified)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    d.abort()
    assert not d.pending and d._preview.table is window.docs.book.datasets[0]


def test_invalid_edit_never_publishes_data_or_resumes_save(workspace, qtbot, monkeypatch):
    window, path = workspace
    d = window.data_view
    d.manual()
    d.edit(0, 0, "1")
    qtbot.waitUntil(lambda: d.modified)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    d.process()
    qtbot.waitUntil(lambda: d._preview.table.types == ("数值", "自动"))
    d.edit(0, 0, "bad")
    window.docs.save()
    qtbot.waitUntil(lambda: not d.jobs.is_busy)
    assert "有效数值" in d.status.text()
    assert d._preview.table.rows[0][0] == "1"
    assert not ProjectFile.read(path)[1].datasets
    assert d.modified


def test_close_waits_for_data_validation_and_honors_save_choice(workspace, qtbot, monkeypatch):
    window, path = workspace
    d = window.data_view
    d.manual()
    d.edit(0, 0, "92")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Save)
    window.close()
    qtbot.waitUntil(lambda: not window.isVisible())
    assert ProjectFile.read(path)[1].datasets[0].rows[0][0] == "92"


def test_declining_model_update_keeps_previous_binding(workspace, qtbot, monkeypatch):
    window, _ = workspace
    d = window.data_view
    d.start("x,y\n1,3\n2,5\n3,7")
    qtbot.waitUntil(lambda: d.pending)
    d.persist(d._preview.table)
    d.bind(False)
    qtbot.waitUntil(lambda: window._vm.pane == "studio")
    m = window.docs.book.current
    original = m.snapshot()
    window._switch_pane("import")
    d.edit(0, 1, "4")
    qtbot.waitUntil(lambda: len(window.docs.book.datasets) == 2)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
    d.bind(True)
    qtbot.waitUntil(lambda: not d.jobs.is_busy)
    assert m.snapshot() == original
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    d.bind(True)
    qtbot.waitUntil(lambda: m.version == 2)
    assert m.revision == original["model_revision"] + 1
    window.docs.rollback()
    assert m.source == original["draft"] and m.version == 1


def test_manual_rows_keep_interior_blanks_and_explicit_additions(workspace, qtbot):
    window, _ = workspace
    d = window.data_view
    d.manual()
    d.edit(2, 1, "5")
    qtbot.waitUntil(lambda: d.modified)
    assert d.prepare_save()
    assert d._preview.table.rows == (("", ""), ("", ""), ("", "5"))
    d.add_row()
    qtbot.waitUntil(lambda: d._preview.rowCount() == 4)
    assert [data.version for data in window.docs.book.datasets] == [1, 2]
