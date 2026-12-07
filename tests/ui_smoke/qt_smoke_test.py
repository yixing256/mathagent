"""Qt 界面冒烟（20-sop-ui-change.md §3 / §4 的 UI 证据部分）。

需要项目锁定的环境：Python 3.11 + PySide6 6.7 + pytest-qt。
本机若无这些依赖，pytest 会整体跳过并在 PR 中如实标注「待补证据」。
运行：pytest tests/ui_smoke -q
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="未安装 PySide6 6.7，Qt 冒烟跳过（待补证据）")
pytest.importorskip("pytestqt", reason="未安装 pytest-qt，Qt 冒烟跳过（待补证据）")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mathagent.__main__ import configure_application  # noqa: E402
from mathagent.app.main_window import MainWindow  # noqa: E402
from mathagent.app.services_bridge import SolveBridge  # noqa: E402
from mathagent.app.views.mode_gate import ModeGate  # noqa: E402


@pytest.fixture()
def window(qtbot, monkeypatch):  # type: ignore[no-untyped-def]
    """跳过启动浮层，避免模态对话框阻塞冒烟。"""
    monkeypatch.setattr(MainWindow, "_restore_and_maybe_gate", lambda self: None)
    widget = MainWindow()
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
    emitted: list[tuple[object, ...]] = []
    bridge.resultReady.connect(lambda *args: emitted.append(args))
    bridge._on_succeeded("T999", object())
    assert emitted == [], "迟到的旧任务结果不得覆盖当前状态"


def test_full_run_pipeline(qtbot, window, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """端到端：运行 → QRunnable 工作线程 → 数值内核 → 结果回填视图。"""
    from mathagent.services.solve_service import production_request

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
    assert window._results_view._solution is solution
    assert window._vm.state == "done"


def test_application_font_is_chinese(qapp) -> None:  # type: ignore[no-untyped-def]
    # qapp 由 pytest-qt 创建，未走 main()；显式应用同一套配置后再断言。
    configure_application(qapp)
    assert "YaHei" in QApplication.font().family()
