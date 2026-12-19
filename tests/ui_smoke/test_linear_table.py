"""Build a continuous LP using only the workbench table and the local solver."""

import os
from pathlib import Path

import pytest
from mathagent.app.views.model_view import TableSetup
from mathagent.app.workspace_window import WorkspaceWindow
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox, QStyle


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    settings = QSettings(str(tmp_path / "linear.ini"), QSettings.Format.IniFormat)
    w = WorkspaceWindow(settings=settings)
    qtbot.addWidget(w)
    w.resize(1280, 720)
    w.show()
    w.docs.open(tmp_path / "blank.mathagent", True)
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy)
    w._tabs["model"].click()
    return w


def capture(widget, name):
    folder = os.environ.get("MATHAGENT_LINEAR_EVIDENCE")
    if folder:
        assert widget.grab().save(str(Path(folder) / f"{name}.png"))


def configure(button, n=2, m=2, *, cancel=False, shrink=False):
    def setup():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, TableSetup)
        try:
            dialog.columns.setValue(n)
            dialog.rows.setValue(m)
            dialog.unit.setText("元")
            if shrink:
                assert "删除" in dialog.hint.text() and "删除" in dialog.apply_button.text()
            if not cancel:
                capture(dialog, "setup")
                dialog.apply_button.click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    assert button.isVisible() and button.isEnabled()
    QTimer.singleShot(0, setup)
    button.click()


def edit(model, row, col, value):
    assert model.setData(model.index(row, col), str(value))


def test_blank_table_solve_and_reopen(window, qtbot, tmp_path):
    w = window
    view = w._model_view
    qtbot.waitUntil(lambda: w._mark.parentWidget() is w._dock)
    capture(w, "start")
    configure(view.blank)
    assert view.model_shape == (2, 2)
    assert w._run_button.isVisible() and w._run_button.isEnabled()
    assert view.to_request()[0].objective == (0, 0)
    for i, (name, profit) in enumerate((("甲", 3), ("乙", 2))):
        edit(view._variables, i, 0, name)
        edit(view._variables, i, 1, "件")
        edit(view._variables, i, 4, profit)
    assert "甲" in view._limits.headerData(2, Qt.Orientation.Horizontal)
    for i, values in enumerate((("总量", "≤", 1, 1, 4), ("原料", "<=", 2, 1, 6))):
        for j, value in enumerate(values):
            edit(view._limits, i, j, value)
    request, error = view.to_request()
    assert not error and request.objective_unit == "元"
    assert request.variables[0].unit == "件"
    assert request.constraints[1].id == "原料"
    for width, height in ((1920, 1080), (1280, 720)):
        w.setFixedSize(width, height)
        qtbot.wait(100)
        capture(w, f"editor-{width}")
    w._run_button.click()
    qtbot.waitUntil(lambda: w._results_view.selected_record is not None, timeout=30000)
    qtbot.waitUntil(lambda: len(w.docs.history) == 1, timeout=10000)
    solution = w._results_view._solution
    assert solution.values == {"甲": 2, "乙": 2}
    assert solution.objective == pytest.approx(10)
    capture(w, "solved")
    w._tabs["model"].click()
    w.docs.write(None)
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy and not w.docs.dirty)
    w.docs.open(tmp_path / "blank.mathagent")
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy)
    assert view.to_request()[0] == request
    edit(view._limits, 0, 4, 3)
    w._run_button.click()
    qtbot.waitUntil(lambda: len(w.docs.history) == 2, timeout=30000)
    w._tabs["compare"].click()
    table = w.compare.table
    qtbot.waitUntil(lambda: table.rowCount() > 0)
    row = next(i for i in range(table.rowCount()) if table.item(i, 0).text() == "objective")
    assert [float(table.item(row, col).text()) for col in (1, 2, 3)] == [10, 9, -1]
    capture(w, "comparison")


def test_resize_and_preserve_other_models(window):
    w = window
    view = w._model_view
    configure(view.blank, cancel=True)
    assert not w.docs.book.models
    configure(view.blank)
    edit(view._variables, 0, 0, "x2")
    assert view.to_request()[0] is None and "重复" in view._error.text()
    edit(view._variables, 0, 0, "x3")
    edit(view._limits, 0, 2, 8)
    before = w.docs.revision_key()
    edit(view._limits, 0, 0, "c3")
    assert w.docs.revision_key() != before
    original = view.to_request()[0]
    configure(view.resize_table, 3, 3)
    larger = view.to_request()[0]
    assert larger.matrix[0] == (8, 0, 0)
    assert larger.variables[2].id == "x4" and larger.constraints[2].id == "c4"
    configure(view.resize_table, cancel=True, shrink=True)
    assert view.to_request()[0] == larger
    configure(view.resize_table, shrink=True)
    assert view.to_request()[0] == original
    first = w.docs.book.active
    configure(view.new_table, 4, 1)
    assert view.model_shape == (4, 1) and len(w.docs.book.models) == 2
    w.docs.select(first)
    w._tabs["model"].click()
    assert view.to_request()[0] == original


def test_compact_orbits_move_and_pause(window, qtbot):
    w = window
    w.review.ball.click()
    assistant = w.review.signal.orbit
    qtbot.waitUntil(lambda: w._mark.parentWidget() is w._dock)
    assert assistant.isVisible() and w._mark.isVisible()
    if w.style().styleHint(QStyle.StyleHint.SH_Widget_Animate):
        for widget in (assistant, w._mark):
            assert widget.timer.isActive()
            first = widget.grab().toImage()
            qtbot.wait(240)
            assert first != widget.grab().toImage()
    capture(w, "orbits")
    w._motion.setChecked(False)
    assert not assistant.timer.isActive() and not w._mark.timer.isActive()
    w._motion.setChecked(True)
    w.review.toggle()
    assert not assistant.timer.isActive()


def test_minimize_with_relation_picker(window, qtbot):
    view = window._model_view
    configure(view.blank, 1, 1)
    view._direction.setCurrentIndex(1)
    edit(view._variables, 0, 2, "")
    edit(view._variables, 0, 4, 1)
    edit(view._limits, 0, 2, 1)
    edit(view._limits, 0, 3, -3)
    cell = view._limits.index(0, 1)
    view._con_table.edit(cell)
    editor = view._con_table.findChild(QComboBox)
    assert editor.currentText() == "≤"
    editor.setCurrentIndex(2)
    editor.activated.emit(2)
    request, _ = view.to_request()
    assert request.constraints[0].sense == ">=" and request.variables[0].lower is None
    window._run_button.click()
    qtbot.waitUntil(lambda: window._results_view.selected_record is not None, timeout=30000)
    assert window._results_view._solution.objective == pytest.approx(-3)
