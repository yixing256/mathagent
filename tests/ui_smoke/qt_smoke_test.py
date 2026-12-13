"""Qt 界面冒烟（20-sop-ui-change.md §3 / §4 的 UI 证据部分）。

需要项目锁定的环境：Python 3.11 + PySide6 6.7 + pytest-qt。
本机若无这些依赖，pytest 会整体跳过并在 PR 中如实标注「待补证据」。
运行：pytest tests/ui_smoke -q
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="未安装 PySide6 6.7，Qt 冒烟跳过（待补证据）")
pytest.importorskip("pytestqt", reason="未安装 pytest-qt，Qt 冒烟跳过（待补证据）")

from mathagent.__main__ import configure_application  # noqa: E402
from mathagent.app.main_window import MainWindow  # noqa: E402
from mathagent.app.services_bridge import SolveBridge  # noqa: E402
from mathagent.app.views.mode_gate import ModeGate  # noqa: E402
from mathagent.services.project_store import ProjectStore  # noqa: E402
from mathagent.services.solve_service import production_request  # noqa: E402
from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture()
def window(qtbot, tmp_path: Path):  # type: ignore[no-untyped-def]
    settings = QSettings(str(tmp_path / "workbench.ini"), QSettings.Format.IniFormat)
    settings.setValue("gate/skip", True)
    project = ProjectStore.create(tmp_path / "project", "界面冒烟")
    widget = MainWindow(project=project, settings=settings)
    qtbot.addWidget(widget)
    widget.show()
    return widget


def test_window_builds(window) -> None:  # type: ignore[no-untyped-def]
    assert window.windowTitle() == "MathAgent 数字建模工作台"
    assert window.styleSheet(), "全局 QSS 未加载"
    assert "@" not in window.styleSheet(), "样式表残留未替换占位符"


def test_theme_toggle_changes_stylesheet(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    light = window.styleSheet()
    qtbot.mouseClick(window._theme_button, Qt.MouseButton.LeftButton)
    dark = window.styleSheet()
    assert dark != light
    assert "#4d86ff" in dark
    qtbot.mouseClick(window._theme_button, Qt.MouseButton.LeftButton)
    assert window.styleSheet() == light


def test_public_mode_hides_advanced_tabs(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    qtbot.mouseClick(window._mode_button, Qt.MouseButton.LeftButton)
    assert window._tabs["ai"].isHidden()
    assert window._tabs["about"].isHidden()
    assert not window._tabs["model"].isHidden()
    qtbot.mouseClick(window._mode_button, Qt.MouseButton.LeftButton)
    assert not window._tabs["ai"].isHidden()


def test_pane_switch(window, qtbot) -> None:  # type: ignore[no-untyped-def]
    qtbot.mouseClick(window._tabs["import"], Qt.MouseButton.LeftButton)
    assert window._stack.currentIndex() == window._pane_index["import"]


def test_gate_escape_does_not_select_mode(qtbot) -> None:  # type: ignore[no-untyped-def]
    gate = ModeGate()
    qtbot.addWidget(gate)
    gate.show()
    qtbot.keyClick(gate, Qt.Key.Key_Escape)
    assert gate.mode is None, "Escape 只能关闭，不能误选模式"


def test_bridge_discards_late_result(qtbot) -> None:  # type: ignore[no-untyped-def]
    bridge = SolveBridge()
    displayed: list[str] = []
    bridge.resultReady.connect(lambda task_id, solution: displayed.append(task_id))
    try:
        bridge.submit(production_request(4.0))
        newer = bridge.submit(production_request(3.0))
        qtbot.waitUntil(lambda: displayed == [newer], timeout=20000)
    finally:
        bridge.shutdown()


def test_full_run_pipeline(qtbot, window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """运行求解子进程，验证工程写入与界面历史回读的同一次计算。"""
    monkeypatch.setattr(
        window._model_view,
        "to_request",
        lambda: (production_request(4.0), None),
    )
    with qtbot.waitSignal(window._bridge.resultReady, timeout=20000) as blocker:
        window._run()
    task_id, solution = blocker.args
    assert solution.solve_status == "optimal"
    assert abs(solution.objective - 10.0) < 1e-6
    view = window._results_view
    qtbot.waitUntil(lambda: view.selected_record is not None, timeout=5000)
    assert view.selected_record.task_id == task_id
    assert view.selected_run_id == window._store.manifest.current_run_id
    assert view._solution.values == solution.values
    assert view._solution.objective == solution.objective
    assert window._vm.state == "done"


def test_ai_button_persists_the_displayed_preview(qtbot, window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from mathagent.ai.client import LLMClient
    from mathagent.app.views import ai_view

    from tests.ai.test_explain_service import profile_with_model
    from tests.contract.helpers import FAKE_ENV, read_fixture, transport_returning

    transport = transport_returning(read_fixture("openai_stream.sse"))
    client = LLMClient(profile_with_model(), transport, FAKE_ENV)
    monkeypatch.setattr(ai_view, "build_client", lambda *args, **kwargs: client)
    window._model_view._example.click()
    window._run_button.click()
    qtbot.waitUntil(lambda: window._results_view.selected_record is not None, timeout=20000)
    panel = window._ai_view
    preview = panel._summary.toPlainText()
    run_id = window._results_view.selected_run_id
    assert "10万元" in preview
    with qtbot.waitSignal(panel.stopped, timeout=5000):
        panel._send.click()
    saved = window._store.load_run(run_id).explanations[-1]
    assert saved["sent_text"] == preview
    assert saved["status"] == "ok"
    assert panel._answer.toPlainText() == saved["text"]


def test_application_font_is_chinese(qapp) -> None:  # type: ignore[no-untyped-def]
    # qapp 由 pytest-qt 创建，未走 main()；显式应用同一套配置后再断言。
    configure_application(qapp)
    assert "YaHei" in QApplication.font().family()
