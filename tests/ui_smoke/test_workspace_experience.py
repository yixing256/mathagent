"""Interaction checks for the production shell, without a live provider."""

import pytest
from mathagent.ai.client import LLMClient
from mathagent.app.views import ai_view, assistant_panel
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.services.api import run_from_record
from mathagent.services.explain_result import summary_line
from mathagent.services.project_store import ProjectStore
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QPushButton, QStyle

from tests.ai.test_explain_service import profile_with_model
from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning
from tests.services.helpers import profit_case


@pytest.fixture
def desk(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    settings = QSettings(str(tmp_path / "work.ini"), QSettings.Format.IniFormat)
    widget = WorkspaceWindow(settings=settings)
    qtbot.addWidget(widget)
    widget.resize(1280, 720)
    widget.show()
    qtbot.waitUntil(lambda: widget._vm.theme == "dark")
    return widget


def test_orbit_keeps_moving_and_follows_the_document(desk, qtbot):
    studio = desk._studio
    art = studio.blank.art
    assert art.isVisible() and not desk._mark.isVisible()
    can_move = bool(art.style().styleHint(QStyle.StyleHint.SH_Widget_Animate))
    if can_move:
        qtbot.wait(920)
        old = art.phase
        qtbot.waitUntil(lambda: old != art.phase)
    studio.create_model("linear")
    assert desk._mark.isVisible() and not art.timer.isActive()
    if can_move:
        qtbot.waitUntil(desk._mark.timer.isActive)
    qtbot.waitUntil(lambda: desk._mark.parentWidget() is desk._dock)
    assert desk._mark.size() == desk._dock.size()
    desk._quiet_charts.setChecked(True)
    desk._tabs["run"].click()
    assert not desk._mark.timer.isActive()
    desk._tabs["studio"].click()
    assert desk._mark.timer.isActive() == can_move
    desk._motion.setChecked(False)
    assert not desk._mark.timer.isActive()
    assert not desk._settings.value("view/orbit", True, type=bool)
    studio.source.click()
    studio.find_source.click()
    studio.query.setText("objective")
    qtbot.keyClick(studio.query, Qt.Key.Key_Return)
    assert studio.editor.textCursor().selectedText() == "objective"
    studio.query.setText("missing_variable")
    qtbot.keyClick(studio.query, Qt.Key.Key_Return)
    assert studio.match_status.text()
    desk._tabs["run"].click()
    assert desk._results_view._build.isVisible()
    desk._results_view._build.click()
    assert desk._vm.pane == "studio"


def test_starting_paths_and_filter(desk, qtbot, monkeypatch):
    monkeypatch.setattr("mathagent.app.views.provider_view.legacy_connections", lambda: [])
    desk._tabs["dynamics"].click()
    desk._dynamics.try_demo.click()
    assert desk._dynamics.demo_panel.isVisible()
    desk._tabs["model"].click()
    model = desk._model_view
    model.from_csv.click()
    assert desk._vm.pane == "import"
    assert desk.data_view.blank.isVisible()
    desk.data_view.start("时间,温度\n0,12\n1,15")
    qtbot.waitUntil(lambda: desk.data_view._preview.rowCount() == 2)
    assert not desk.docs.book.datasets
    desk._tabs["model"].click()
    model.production.click()
    assert model.model_shape == (2, 1) and model.starts.isHidden()
    desk._tabs["providers"].click()
    panel = desk._providers
    qtbot.waitUntil(lambda: panel.listing.count() > 0)
    panel.filter.setText("no match here")
    assert panel.no_match.isVisible()
    assert all(panel.listing.item(i).isHidden() for i in range(panel.listing.count()))
    panel.filter.clear()
    assert not panel.listing.item(0).isHidden()


def test_editable_explanation_per_run_and_project(desk, qtbot, tmp_path, monkeypatch):
    store = ProjectStore.create(tmp_path / "first", "历史")
    case = profit_case()
    one, two = (
        store.save_run(case.problem, case.solution, task_id=key, run_id=key)
        for key in ("one", "two")
    )
    original = summary_line(run_from_record(one))
    desk._use_project(store, "历史", 2)
    results = desk._results_view
    qtbot.waitUntil(lambda: results.selected_run_id == "two")
    desk._tabs["run"].click()
    results._explain.click()
    panel = desk._ai_view
    assert panel.isVisible() and not panel._summary.isReadOnly()
    panel._summary.setPlainText("  ")
    assert not panel._send.isEnabled()
    panel._summary.setPlainText("第二次的草稿")
    results._history.setCurrentIndex(results._history.findData("one"))
    qtbot.waitUntil(lambda: results.selected_run_id == "one")
    assert panel._summary.toPlainText() == original
    panel.compare.click()
    assert panel.reference.isVisible() and panel.reference.isReadOnly()
    assert panel.reference.toPlainText() == original
    panel._summary.setPlainText("只发送这段文字\n请解释机时约束")
    panel._prompts.findChildren(QPushButton)[0].click()
    draft = panel._summary.toPlainText()
    assert draft.endswith("解释关键约束") and panel._worker is None
    panel._restore.click()
    assert panel._summary.toPlainText() == original
    panel._restore.click()
    assert panel._summary.toPlainText() == draft
    client = LLMClient(
        profile_with_model(), transport_returning(read_fixture("openai_stream.sse")), FAKE_ENV
    )
    monkeypatch.setattr(ai_view, "provider_client", lambda _: client)
    with qtbot.waitSignal(panel.stopped, timeout=5000):
        desk._run_current()
    saved = store.load_run(one.run_id)
    assert saved.explanations[-1]["sent_text"] == draft
    assert saved.explanations[-1]["status"] == "ok"
    assert summary_line(run_from_record(saved)) == original
    results._history.setCurrentIndex(results._history.findData("two"))
    qtbot.waitUntil(lambda: results.selected_run_id == two.run_id)
    assert panel._summary.toPlainText() == "第二次的草稿"
    other = ProjectStore.create(tmp_path / "other", "新工程")
    panel.select_run(other, None)
    assert not panel._drafts and panel._summary.isHidden()


def test_cancelled_assistant_restores_text_and_keeps_model(desk, qtbot, monkeypatch):
    studio = desk._studio
    studio.create_model("linear")
    original = studio.editor.toPlainText()
    studio.prompt.setPlainText("修改上限")

    def blocked(*args, **kwargs):
        raise ValueError("取消后的迟到响应")

    monkeypatch.setattr(assistant_panel, "generate_script", blocked)
    studio.send.click()
    assert studio.jobs.is_busy
    assert studio.stop.isVisible()
    studio.stop.click()
    qtbot.wait(80)
    assert not studio.jobs.is_busy and studio.send.isEnabled()
    assert studio.prompt.toPlainText() == "修改上限"
    assert studio.editor.toPlainText() == original
    assert "迟到响应" not in studio.chat.toPlainText()


def test_assistant_reuse_and_revert(desk, qtbot, tmp_path):
    desk._use_project(ProjectStore.create(tmp_path / "revert", "撤销"), "撤销", 0)
    studio = desk._studio
    studio.create_model("linear")
    original = studio.editor.toPlainText()
    studio.prompt.setPlainText("我要建一个电机的pid")
    studio.send.click()
    assert studio.prompt.isEnabled()
    studio.prompt.setPlainText("下一问")
    qtbot.waitUntil(lambda: desk._results_view.selected_record is not None, timeout=20000)
    assert studio.editor.toPlainText() != original
    assert studio.revert.isVisible()
    studio.recall.click()
    assert studio.prompt.toPlainText() == "下一问\n我要建一个电机的pid"
    studio.revert.click()
    assert studio.editor.toPlainText() == original
    assert studio.revert.isHidden() and studio.inspector.isHidden()
    studio.clear_chat.click()
    assert studio.recall.isHidden() and studio.prompt.document().isEmpty()


def test_history_shared_draft(desk, qtbot):
    studio = desk._studio
    docs = desk.docs
    studio.create_model("dynamic")
    qtbot.wait(25)
    first = docs.book.current
    assert first.name == "动态仿真 1"
    desk._switch_pane("dynamics")
    desk._dynamics.mode.setCurrentIndex(desk._dynamics.mode.findData("pid"))
    desk._dynamics.params.setText("4, 1, 0")
    desk._dynamics._edited()
    desk._switch_pane("studio")
    assert len(docs.book.models) == 1
    assert "4.0, 1.0, 0.0" in studio.editor.toPlainText()
    docs.travel(-1)
    assert desk._vm.pane == "dynamics"
    docs.travel(1)
    assert desk._vm.pane == "studio"
    docs.duplicate()
    assert docs.book.current.name == "动态仿真 2"
    docs.select(first.key)
    docs.travel(-1)
    assert docs.book.current.name == "动态仿真 2"
    desk._switch_pane("providers")
    assert not docs.forward.isEnabled()
    docs.travel(-1)
    assert desk._vm.pane == "studio"


def test_library_data_versions_and_manual_update(desk, qtbot, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("测量", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    desk._switch_pane("guide")
    desk.guide.go.click()
    qtbot.waitUntil(lambda: not desk._studio.jobs.is_busy)
    assert desk.docs.book.current.name == "曲线拟合 1"
    desk._switch_pane("import")
    d = desk.data_view
    d.start("x,y\n0,1\n1,3\n2,5")
    qtbot.waitUntil(lambda: d.pending)
    d.save.click()
    d.new.click()
    qtbot.waitUntil(lambda: desk._vm.pane == "studio")
    first = desk.docs.book.current
    assert first.version == 1 and first.name == "曲线拟合 2"
    desk.docs.duplicate()
    second = desk.docs.book.current
    desk._switch_pane("import")
    d.edit(0, 1, "2")
    qtbot.waitUntil(lambda: len(desk.docs.book.datasets) == 2)
    assert first.version == second.version == 1
    d.update_model.click()
    qtbot.waitUntil(lambda: second.version == 2)
    assert first.version == 1
    desk.docs.rollback()
    assert desk.docs.book.current.version == 1
    desk._switch_pane("compare")
    assert "两次" in desk.compare.note.text()
