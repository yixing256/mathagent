"""Check privacy, model ownership and stale trials with an offline provider."""

import os
import tomllib
from pathlib import Path

import pytest
from mathagent.app.views.overlay import Archive
from mathagent.app.views.provider_view import saved_connection
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.core.dynamic_types import TimeResponse
from mathagent.services import providers
from mathagent.services.model_script import EXAMPLES, parse_script
from mathagent.services.review_mcp import available
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QInputMethodEvent, QKeyEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, transport_sequence
from tests.contract.test_review_tools import SOURCE, response
from tests.contract.test_studio_providers import stream


@pytest.fixture
def review_window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard)
    settings = QSettings(str(tmp_path / "review.ini"), QSettings.Format.IniFormat)
    window = WorkspaceWindow(settings=settings)
    qtbot.addWidget(window)
    window.resize(1280, 720)
    window.show()
    qtbot.waitUntil(lambda: window._vm.theme == "dark")
    return window


def capture(window, qtbot, state):
    folder = os.environ.get("MATHAGENT_REVIEW_EVIDENCE")
    if folder:
        for width, height in ((1920, 1080), (1280, 720)):
            window.setFixedSize(width, height)
            qtbot.wait(140)
            assert window.grab().save(str(Path(folder) / f"{state}-{width}.png"))


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_chat_keys(review_window, qtbot, monkeypatch, key):
    w = review_window
    studio, assistant = w._studio, w.review
    sent = []
    monkeypatch.setattr(
        "mathagent.app.views.studio.generate", lambda view: sent.append(view.prompt.toPlainText())
    )
    monkeypatch.setattr(assistant, "start", lambda text, _: sent.append(text))
    for edit in (studio.prompt, assistant.input):
        if edit is assistant.input:
            assistant.ball.click()
        edit.setFocus()
        sent.clear()
        qtbot.keyClick(edit, key)
        assert not sent and not edit.toPlainText()
        edit.insertPlainText("第一行")
        QApplication.sendEvent(edit, QInputMethodEvent("pin", []))
        qtbot.keyClick(edit, key)
        assert not sent
        QApplication.sendEvent(edit, QInputMethodEvent())
        repeat = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, "", True)
        QApplication.sendEvent(edit, repeat)
        assert not sent
        qtbot.keyClick(edit, key, Qt.KeyboardModifier.ShiftModifier)
        edit.insertPlainText("第二行")
        assert not sent and edit.toPlainText() == "第一行\n第二行"
        qtbot.keyClick(edit, key)
        assert sent == ["第一行\n第二行"]
        edit.setPlainText("下一条")
        qtbot.keyClick(edit, key, Qt.KeyboardModifier.ControlModifier)
        assert sent == ["第一行\n第二行", "下一条"]


def test_provider_and_permission_menus(review_window, qtbot):
    w = review_window
    w._studio.load(list(EXAMPLES.values())[2], "整数规划 1", named=True)
    a = w.review
    a.ball.click()
    folder = os.environ.get("MATHAGENT_REVIEW_EVIDENCE")

    def snapshot(widget, name):
        if folder:
            qtbot.wait(100)
            assert widget.grab().save(str(Path(folder) / (name + ".png")))

    assert a.signal.isVisible() and not a.text.isVisible()
    assert a.model.menu() is w._picker
    assert a.mode.currentText() == "普通调参"
    assert "整数约束" in a.notice.text()
    wheel = QWheelEvent(
        QPoint(),
        QPoint(),
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(a.mode, wheel)
    assert a.mode.currentText() == "普通调参"
    capture(w, qtbot, "assistant")
    for theme in ("dark", "light"):
        if theme != w._vm.theme:
            w._theme_button.click()
            qtbot.waitUntil(lambda: w._vm.theme == "light")
        snapshot(a.panel, "panel-" + theme)
        w._picker.popup(a.model.mapToGlobal(QPoint()))
        qtbot.waitUntil(w._picker.isVisible)
        assert sum(action.isChecked() for action in w._picker.actions()) == 1
        snapshot(w._picker, "models-" + theme)
        w._picker.hide()
        a.mode.showPopup()
        qtbot.waitUntil(a.mode.view().isVisible)
        snapshot(a.mode.view().window(), "modes-" + theme)
        a.mode.hidePopup()
    qtbot.keyClick(a.mode, Qt.Key.Key_Down)
    assert a.mode.currentText() == "模型修改" and "仅本轮" in a.notice.text()
    a.share.setChecked(False)
    assert not a.mode.isVisible() and a.mode.currentText() == "普通调参"
    assert "仅对话" in a.signal.provider.text()
    a.note("我", "我的约束条件是否冲突？")
    assert not a.signal.isVisible() and a.text.isVisible()
    a.fresh()
    assert a.signal.isVisible() and not a.text.isVisible()
    long_name = "custom-model-" + "1234567890" * 6
    w._use_connection(providers.Connection("deepseek", model=long_name))
    assert long_name in a.model.toolTip() and "…" in a.model.text()
    assert a.panel.width() <= 390


def test_compare_same_document_from_rail(review_window, qtbot, tmp_path):
    w = review_window
    w.docs.open(tmp_path / "两次运行.mathagent", True)
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy)
    studio = w._studio
    source = list(EXAMPLES.values())[1]
    studio.load(source, "生产分配", named=True)
    studio.execute.click()
    qtbot.waitUntil(lambda: len(w.docs.history) == 1, timeout=25000)
    studio.editor.setPlainText(source.replace("120, 150", "120, 120"))
    studio.execute.click()
    qtbot.waitUntil(lambda: len(w.docs.history) == 2, timeout=25000)
    assert w._tabs["compare"].shortcut().toString() == "Alt+7"
    w._tabs["compare"].click()
    page = w.compare
    qtbot.waitUntil(lambda: page.table.rowCount() > 0)
    assert page.a.currentIndex() == 0 and page.b.currentIndex() == 1
    row = next(
        i for i in range(page.table.rowCount()) if page.table.item(i, 0).text() == "objective"
    )
    assert [float(page.table.item(row, i).text()) for i in (1, 2, 3)] == [3150, 3000, -150]
    capture(w, qtbot, "compare")


def test_run_ball_clears_time_ticks_and_respects_saved_position(review_window, qtbot):
    w = review_window
    w._switch_pane("run")
    capture(w, qtbot, "review-history-empty")
    series = TimeResponse((0, 10, 20), (0, 0.8, 1), (1.5, 1.1, 1), 1, (), {})
    w._results_view.set_solution("run-test", series)
    chart = w._results_view._response_chart
    ball = w.review.ball
    for size in ((1920, 1080), (1280, 720)):
        w.setFixedSize(*size)
        qtbot.waitUntil(lambda: chart.isVisible() and ball.isVisible())
        tick_bottom = chart._tracks()[1].bottom() + 7 + chart.fontMetrics().height()
        assert ball.mapToGlobal(QPoint()).y() > chart.mapToGlobal(QPoint()).y() + tick_bottom
    capture(w, qtbot, "review-history")
    ball.click()
    capture(w, qtbot, "review-history-expanded")
    saved = QPoint(870, 314)
    w._settings.setValue("review/ball", saved)
    w._switch_pane("import")
    w._switch_pane("run")
    assert ball.isVisible() and ball.pos() == saved


def test_partial_input_expires_proposal(review_window, qtbot, tmp_path):
    w = review_window
    w._switch_pane("dynamics")
    w._dynamics.start_model(parse_script(SOURCE).model, {})
    a = w.review
    a.ball.click()
    assert a.panel.isVisible()
    capture(w, qtbot, "review-initial")
    original = w.docs.book.current.source
    assert a.panel.width() <= 390 and a.panel.height() <= 425
    a.start("超调不超过 5%", 5)
    qtbot.waitUntil(lambda: not a.job.is_busy, timeout=20000)
    assert a.candidate and a.apply.isVisible()
    assert a.chart.height() >= 220 and a.chart.isVisible()
    assert a.panel.y() > 124
    capture(w, qtbot, "review-candidate")
    target = w._dynamics.target
    value = target.text()
    target.clear()
    assert not a.candidate and not a.apply.isVisible()
    assert w.docs.book.current.source == original
    capture(w, qtbot, "review-invalid")
    target.setText(value)
    assert not a.candidate
    a.accept()
    assert not w._bridge.is_busy
    old = a.chat
    a.fresh()
    a.note("我", "private-review-message")
    a.remember("我", "private-builder-message")
    path = tmp_path / "分析.mathagent"
    w.docs.write(path)
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy)
    for item in (old, a.chat, a.builder):
        scope = (item.scope[0], w._store.identity, item.scope[2])
        assert a.db.load(scope, item.key).messages == item.messages
    assert b"private-review-message" not in path.read_bytes()
    assert b"private-builder-message" not in path.read_bytes()


def test_accept_once_then_undo_without_losing_new_edits(review_window, qtbot, tmp_path):
    w = review_window
    w.docs.open(tmp_path / "试调.mathagent", True)
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy)
    w._switch_pane("dynamics")
    w._dynamics.start_model(parse_script(SOURCE).model, {})
    a = w.review
    a.ball.click()
    draft = w.docs.book.current
    original = tomllib.loads(draft.source)
    a.start("超调不超过 5%", 5)
    qtbot.waitUntil(lambda: not a.job.is_busy, timeout=20000)
    assert a.candidate and a.candidate.chosen
    expected = a.candidate.chosen.changes["parameters"]
    assert not w._store.run_ids
    a.accept()
    a.accept()
    qtbot.waitUntil(lambda: w._run_count == 1 and not w._bridge.is_busy, timeout=30000)
    assert len(w._store.run_ids) == 1
    assert tomllib.loads(draft.source)["parameters"] == expected
    w.docs.book.rename(draft.key, "热过程")
    w._switch_pane("dynamics")
    w._dynamics.target.setText("1.5")
    w.docs.rollback()
    restored = tomllib.loads(draft.source)
    assert restored["parameters"] == original["parameters"]
    assert restored["target"] == 1.5 and draft.name == "热过程"


def test_new_model_forks_builder_history(review_window):
    w = review_window
    w._studio.load(SOURCE, "第一版")
    a = w.review
    a.remember("我", "初始模型")
    scope, key = a.builder.scope, a.builder.key
    w._studio._ai_pending = True
    a.remember("我", "再建一个")
    w._studio.load(SOURCE, "第二版")
    w._studio._ai_pending = False
    a.remember("本机求解", "完成")
    assert a.builder.key != key and a.builder.scope != scope
    assert a.db.load(scope, key).messages == [("我", "初始模型")]
    assert a.db.load(a.builder.scope, a.builder.key).messages[-1] == ("本机求解", "完成")


def test_probe_is_explicit_and_saved(review_window, qtbot, monkeypatch):
    w = review_window
    monkeypatch.setattr(providers, "default_env", lambda: {})
    monkeypatch.setattr(providers, "_preset_address", lambda _: "")
    monkeypatch.setattr(providers, "KeyringStore", providers_memory)
    monkeypatch.setattr(providers, "randrange", lambda *_: 497625)
    op = providers.open_client
    calls = []
    transport = transport_sequence(
        [
            (200, response("openai").replace("get_parameters", "test_number")),
            (200, stream("497625")),
        ],
        calls,
    )
    monkeypatch.setattr(providers, "open_client", lambda p, env: op(p, env, transport))
    w._switch_pane("providers")
    panel = w._providers
    qtbot.waitUntil(lambda: not panel.jobs.is_busy)
    assert not calls
    capture(w, qtbot, "review-probe")
    panel.address.setText(FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"])
    panel.key.setText(FAKE_KEY)
    panel.probe.click()
    qtbot.waitUntil(lambda: not panel.jobs.is_busy)
    assert len(calls) == 2 and "均已验证" in panel.feedback.text()
    assert not available(saved_connection(w._settings))
    panel.save.click()
    qtbot.waitUntil(lambda: not panel.jobs.is_busy)
    assert available(saved_connection(w._settings)) and available(w._studio.connection)


@pytest.mark.parametrize("studio", [True, False])
def test_project_conversations(review_window, qtbot, tmp_path, studio):
    w = review_window
    a = w.review
    for name in ("温度", "流量"):
        w._studio.load(SOURCE, name, named=True)
        a.remember("我", name + "建模")
        a.note("我", name + "调参")
    w.docs.write(tmp_path / "工程.mathagent")
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy)
    assert a.ball.isVisible()
    dialog = Archive(a, studio)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.listing.count() == 2 and dialog.item is not None)
    dialog.search.setText("温度")
    qtbot.waitUntil(lambda: dialog.listing.count() == 1 and dialog.item is not None)
    key = dialog.item.key
    dialog.resume()
    assert w.docs.book.current.name == "温度"
    assert a.conversation(studio).key == key
    assert a.conversation(studio).messages == [("我", "温度建模" if studio else "温度调参")]
    if studio:
        w._studio.clear_chat.click()
        a.remember("我", "另一条")
    else:
        a.fresh()
        a.note("我", "另一条")
    assert len(a.db.listing(a.conversation(studio).scope)) == 2


def test_studio_review_latest_draft(review_window, qtbot, monkeypatch):
    w = review_window
    w._studio.load(SOURCE, "温控")
    w._studio.editor.setPlainText(SOURCE.replace("2.4", "3.17"))
    a = w.review
    assert a.ball.isVisible()
    a.ball.click()
    calls = []
    from dataclasses import replace

    from mathagent.ai.client import LLMClient
    from mathagent.ai.profiles import OPENAI_COMPATIBLE

    client = LLMClient(
        replace(OPENAI_COMPATIBLE, default_model="fixture"),
        transport_sequence([(200, stream('{"changes":{"parameters":[1.9,0.6,0]}}'))], calls),
        FAKE_ENV,
    )
    monkeypatch.setattr("mathagent.app.views.overlay.provider_client", lambda _: client)
    a.input.setPlainText("请把 Kp 调低")
    a.send.click()
    qtbot.waitUntil(lambda: not a.job.is_busy)
    assert "3.17" in str(calls[0]["body"]) and a.candidate
    assert "3.17" in w.docs.book.current.source
    w._studio.editor.setPlainText(SOURCE)
    assert not a.candidate


def test_one_turn_model_permission(review_window, qtbot, monkeypatch, tmp_path):
    from dataclasses import replace

    from mathagent.ai.client import LLMClient
    from mathagent.ai.profiles import OPENAI_COMPATIBLE

    w = review_window
    w.docs.open(tmp_path / "试算.mathagent", True)
    qtbot.waitUntil(lambda: not w.docs.jobs.is_busy)
    source = list(EXAMPLES.values())[3]
    w._studio.load(source, "箱体设计", named=True)
    a = w.review
    a.ball.click()
    assert a.mode.isVisible() and a.mode.currentText() == "普通调参"
    body = (
        '{"changes":{"variables":{"w":[2,0.1,20]},"objective":"w+h",'
        '"constraints":[["w+h","<=",12]]}}'
    )
    client = LLMClient(
        replace(OPENAI_COMPATIBLE, default_model="fixture"),
        transport_sequence([(200, stream(body))] * 3),
        FAKE_ENV,
    )
    monkeypatch.setattr("mathagent.app.views.overlay.provider_client", lambda _: client)
    capture(w, qtbot, "normal")
    for turn, mode in enumerate(("自动优化", "模型修改", "模型修改")):
        a.mode.setCurrentText(mode)
        a.input.setPlainText("把 w 上限改为20，目标改为 w+h，约束改为 w+h 不超过12")
        a.send.click()
        qtbot.waitUntil(lambda: not a.job.is_busy, timeout=15000)
        assert w.docs.book.current.source == source and not w._store.run_ids
        if mode == "自动优化":
            assert not a.candidate and not a.apply.isVisible()
            assert "未授权" in a.text.toPlainText()
            capture(w, qtbot, "protected")
            continue
        preview = a.text.toPlainText()
        assert "上界   10 → 20" in preview and "目标函数" in preview and "约束" in preview
        assert "试算结果" in preview and "目标值    12" in preview
        assert a.mode.currentText() == "普通调参" and a.apply.isVisible()
        if turn == 1:
            capture(w, qtbot, "edit")
            a.discard.click()
            assert not a.candidate and a.mode.isVisible()
        else:
            a.apply.click()
    qtbot.waitUntil(lambda: w._run_count == 1 and not w._bridge.is_busy, timeout=30000)
    model = tomllib.loads(w.docs.book.current.source)
    assert model["variables"]["w"] == [2, 0.1, 20] and model["variables"]["h"] == [1, 0.1, 10]
    assert model["objective"] == "w+h" and model["constraints"] == [["w+h", "<=", 12]]
    w.docs.rollback()
    assert w.docs.book.current.source == source


def test_data_page_and_opt_out(review_window, qtbot, monkeypatch):
    import json
    from dataclasses import replace

    from mathagent.ai.client import LLMClient
    from mathagent.ai.profiles import OPENAI_COMPATIBLE
    from mathagent.core.book import Dataset

    w = review_window
    w._switch_pane("import")
    w.data_view.display(
        Dataset("数据", ("温度", "密码"), tuple((str(350 + i), "private") for i in range(6)))
    )
    a = w.review
    calls = []
    client = LLMClient(
        replace(OPENAI_COMPATIBLE, default_model="fixture"),
        transport_sequence([(200, stream("了解")), (200, stream("好的"))], calls),
        FAKE_ENV,
    )
    monkeypatch.setattr("mathagent.app.views.overlay.provider_client", lambda _: client)
    a.ball.click()
    for share in (True, False):
        a.share.setChecked(share)
        a.input.setPlainText("当前表格有几列")
        a.send.click()
        qtbot.waitUntil(lambda: not a.job.is_busy)
    first, second = (str(json.loads(call["body"])) for call in calls)
    assert "温度" in first and "354" in first and "355" not in first
    assert "private" not in first
    assert "温度" not in second and "354" not in second


def test_archive_management(review_window, qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QInputDialog

    a = review_window.review
    a.note("我", "第一次提问")
    a.fresh()
    a.note("我", "另一个话题")
    d = Archive(a, False)
    qtbot.addWidget(d)
    d.show()
    qtbot.waitUntil(lambda: d.item is not None and d.item.key == a.chat.key)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("调参记录", True))
    d.rename()
    qtbot.waitUntil(lambda: d.item is not None and d.item.title == "调参记录")
    path = tmp_path / "对话.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(path), ""))
    d.export()
    assert "另一个话题" in path.read_text(encoding="utf-8")
    d.remove()
    assert d.listing.count() == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    d.remove()
    qtbot.waitUntil(lambda: d.item is not None and d.listing.count() == 1)
    assert not a.chat.messages
    assert d.item.title == "第一次提问"
    d.search.setText("没有匹配")
    qtbot.waitUntil(lambda: "没有匹配" in d.viewer.toPlainText())
    assert d.item is None and not any(button.isEnabled() for button in d.buttons)


def providers_memory():
    from mathagent.ai.secure_store import MemoryStore

    return MemoryStore()
