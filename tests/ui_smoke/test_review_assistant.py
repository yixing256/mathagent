"""Check privacy, model ownership and stale trials with an offline provider."""

import os
import tomllib
from pathlib import Path

import pytest
from mathagent.app.views.provider_view import saved_connection
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.core.dynamic_types import TimeResponse
from mathagent.services import providers
from mathagent.services.model_script import parse_script
from mathagent.services.review_mcp import available
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtWidgets import QMessageBox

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


def providers_memory():
    from mathagent.ai.secure_store import MemoryStore

    return MemoryStore()
