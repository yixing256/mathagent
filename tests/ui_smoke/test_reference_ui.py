"""The Qt window must stay alive until its explanation thread has stopped."""

from __future__ import annotations

import time
from threading import Event

from mathagent.services.api import ExplainOutcome
from pytestqt.qtbot import QtBot
from tools.reference_ui import ReferenceWindow


def test_close_waits_for_worker_without_blocking_gui(qtbot: QtBot, monkeypatch) -> None:
    started = Event()

    class SlowService:
        def settings_state(self):
            return "not_configured", "本地回放"

        def explain(self, run, on_delta, should_stop):
            started.set()
            while not should_stop():
                time.sleep(0.01)
            return ExplainOutcome("canceled", "", "", "", {})

    monkeypatch.setattr(ReferenceWindow, "_service", lambda self: SlowService())
    window = ReferenceWindow()
    qtbot.addWidget(window)
    window.show()
    assert [window.table.item(i, 0).text() for i in range(2)] == ["甲", "乙"]
    window.explain.click()
    qtbot.waitUntil(started.is_set)
    window.close()
    qtbot.waitUntil(lambda: not window.isVisible())
    assert window._worker is not None and window._worker.isFinished()
