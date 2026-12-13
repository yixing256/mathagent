"""Normal workbench entry, real worker and editable history, with offline AI replies."""

import json
import os
from pathlib import Path

import pytest
from mathagent import __main__ as entry
from mathagent.ai.secure_store import MemoryStore
from mathagent.app.views.provider_view import ProviderPanel, saved_connection
from mathagent.app.workspace_window import WorkspaceWindow
from mathagent.services import providers
from mathagent.services.model_script import EXAMPLES
from mathagent.services.project_store import ProjectStore
from PySide6.QtCore import QEvent, QObject, QSettings, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QWidget

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, transport_returning
from tests.contract.test_studio_providers import stream


def capture(window, qtbot, state):
    destination = os.environ.get("MATHAGENT_STUDIO_EVIDENCE")
    if not destination:
        return
    folder = Path(destination)
    folder.mkdir(exist_ok=True, parents=True)
    for width, height in ((1920, 1080), (1280, 720)):
        window.setFixedSize(width, height)
        qtbot.wait(450)
        image = window.grab()
        assert window.size().width() == width
        assert image.save(str(folder / f"{state}-{width}.png"))


@pytest.fixture
def studio_window(qapp, qtbot, tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "local.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr("mathagent.app.main_window.QSettings", lambda *_: settings)
    windows = []
    show = WorkspaceWindow.show

    def observe(window):
        windows.append(window)
        show(window)

    monkeypatch.setattr(WorkspaceWindow, "show", observe)
    monkeypatch.setattr(entry, "QApplication", lambda _: qapp)
    monkeypatch.setattr(QApplication, "exec", lambda *_: 0)
    assert entry.main() == 0
    window = windows[0]
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window._vm.theme == "dark")
    store = ProjectStore.create(tmp_path / "模型工程", "模型工程")
    window._use_project(store, "模型工程", 0)
    return window


def wait_record(window, qtbot, count):
    results = window._results_view
    qtbot.waitUntil(
        lambda: window._run_count == count
        and results.selected_record is not None
        and results.selected_run_id == window._current_run_id,
        timeout=30000,
    )
    return results.selected_record


def test_builder_clicks_stay_in_main_window(studio_window, qapp, qtbot):
    view = studio_window._studio
    builder = view.builder
    shown = []

    class ObserveWindows(QObject):
        def eventFilter(self, target, event):
            # A temporary window can already be gone when mouseClick returns.
            if (
                event.type() == QEvent.Type.Show
                and isinstance(target, QWidget)
                and target.isWindow()
                and target.windowType() == Qt.WindowType.Window
                and target is not studio_window
            ):
                shown.append((target.metaObject().className(), target.width(), target.height()))
            return False

    observer = ObserveWindows()
    qapp.installEventFilter(observer)
    try:
        start = next(
            button
            for button in view.blank.findChildren(QPushButton)
            if button.accessibleName() == "线性规划"
        )
        qtbot.mouseClick(start, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(builder.library.isVisible)
        assert not shown
        for index in (0, 3):
            item = builder.library.item(index)
            pos = builder.library.visualItemRect(item).center()
            qtbot.mouseClick(builder.library.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            assert not shown
        assert builder.tables["变量"].rowCount() == builder.tables["约束"].rowCount() == 2
        qtbot.mouseClick(builder.undo, Qt.MouseButton.LeftButton)
        assert builder.tables["约束"].rowCount() == 1
        assert not shown
    finally:
        qapp.removeEventFilter(observer)


def test_build_from_components(studio_window, qtbot, tmp_path, monkeypatch):
    window = studio_window
    view = window._studio
    window.setFixedSize(1280, 720)
    view.new.menu().actions()[1].trigger()
    builder = view.builder
    library = builder.library
    qtbot.waitUntil(library.isVisible)
    for index in (0, 3):
        pos = library.visualItemRect(library.item(index)).center()
        qtbot.mouseClick(library.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    variables = builder.tables["变量"]
    variables.item(0, 3).setText("3")
    variables.item(1, 3).setText("2")
    constraints = builder.tables["约束"]
    constraints.item(0, 0).setText("2, 1")
    constraints.item(0, 2).setText("8")
    constraints.item(1, 0).setText("1, 2")
    constraints.item(1, 2).setText("7")
    capture(window, qtbot, "builder")
    view.source.click()
    source = view.editor.toPlainText()
    assert "matrix = [[2, 1], [1, 2]]" in source
    view.visual.click()
    view.execute.click()
    window._tabs["dynamics"].click()
    assert wait_record(window, qtbot, 1).input_snapshot["script"] == source
    assert window._results_view._solution.objective == pytest.approx(13)
    assert window._vm.pane == "dynamics"
    window._tabs["studio"].click()
    assert builder.isVisible() and view.inspector.isVisible()
    capture(window, qtbot, "assembled")
    target = tmp_path / "生产计划.toml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    view._templates()
    view.template_menu.actions()[0].trigger()
    qtbot.waitUntil(lambda: not view.jobs.is_busy and target.is_file())
    view.create_model("integer")
    view._templates()
    view.template_menu.actions()[-1].trigger()
    qtbot.waitUntil(lambda: not view.jobs.is_busy and view._name == "生产计划")
    assert builder.isVisible() and view.editor.toPlainText() == source
    builder.tables["变量"].cellWidget(1, 4).setCurrentText("整数")
    assert 'integer = ["x2"]' in view.editor.toPlainText()
    assert view.title.text().startswith("生产计划")
    builder.undo.click()
    assert view.editor.toPlainText() == source
    view.create_model("nonlinear")
    builder.apply_task("决策变量")
    builder.apply_task("平方和目标")
    view.execute.click()
    wait_record(window, qtbot, 2)
    assert window._results_view._solution.objective == pytest.approx(0, abs=1e-7)
    view.create_model("dynamic")
    builder.apply_task("二阶系统")
    builder.apply_task("PID 控制")
    builder.fields["parameters"].setText("3, .4, 0")
    builder.fields["parameters"].editingFinished.emit()
    builder.debug.click()
    qtbot.waitUntil(lambda: window._vm.pane == "dynamics")
    dynamics = window._dynamics
    assert len(dynamics.model.a) == 2 and dynamics.model.mode == "pid"
    assert dynamics.current_model().parameters == (3, 0.4, 0)
    window._run_current()
    wait_record(window, qtbot, 3)
    assert dynamics.response is not None
    capture(window, qtbot, "simulation")


def test_five_families(studio_window, qtbot, monkeypatch, tmp_path):
    window = studio_window
    view = window._studio
    assert view.blank.isVisible() and view.editor.document().isEmpty()
    assert not window._model_view._preview.isVisible() and window._dynamics.demo_panel.isHidden()
    assert not view.execute.isEnabled()
    capture(window, qtbot, "entry")
    view.toggle.click()
    qtbot.waitUntil(view.drawer.isHidden)
    view.toggle.click()
    qtbot.waitUntil(lambda: view.drawer.width() == 304)
    for i, source in enumerate(EXAMPLES.values(), 1):
        view.examples.actions()[i - 1].trigger()
        assert view.editor.toPlainText() == source and view.execute.isEnabled()
        view.validate.click()
        qtbot.waitUntil(lambda: view.active is not None)
        view.execute.click()
        record = wait_record(window, qtbot, i)
        assert record.input_snapshot["script"] == source
        assert view.output.property("state") != "bad", view.output.text()
        if i == 1:
            qtbot.waitUntil(lambda: view.fit.plot is not None)
            assert window._results_view._solution.rss < 10
            capture(window, qtbot, "fit")
            window._theme_button.click()
            assert view.inspector.isVisible()
            window._theme_button.click()
            view.history.emit()
            assert window._results_view._fit_chart.isVisible()
            exported = tmp_path / "拟合.png"
            monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_, p=exported: (str(p), ""))
            window._results_view._export_png.click()
            qtbot.waitUntil(exported.exists)
            window._restore_button.click()
            qtbot.waitUntil(lambda: not window._jobs.is_busy)
            assert view.editor.toPlainText() == source
        if i == 2:
            assert window._results_view._solution.objective == pytest.approx(3150)
        if i == 3:
            assert window._results_view._solution.objective == pytest.approx(1210)
        if i == 4:
            assert window._results_view._solution.objective == pytest.approx(32)
    view.command.setText("set dt = 0")
    qtbot.keyClick(view.command, Qt.Key.Key_Return)
    view.execute.click()
    qtbot.waitUntil(lambda: view.output.property("state") == "bad")
    assert window._run_count == 5
    capture(window, qtbot, "invalid")
    view.command.setText("undo")
    qtbot.keyClick(view.command, Qt.Key.Key_Return)
    assert "dt = 0.05" in view.editor.toPlainText()
    view.new.menu().actions()[4].trigger()
    samples = tmp_path / "测量.csv"
    samples.write_text("x,y\n0,2\n1,5\n2,8\n3,11\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(samples), ""))
    view.csv.click()
    qtbot.waitUntil(lambda: "11.0" in view.editor.toPlainText() and not view.jobs.is_busy)
    assert view.builder.isVisible() and view.builder.fields["formula"].text() == "a*x + b"
    view.execute.click()
    wait_record(window, qtbot, 6)
    assert window._results_view._solution.parameters == pytest.approx({"a": 3, "b": 2})
    target = tmp_path / "文档.toml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    view.save_file.click()
    qtbot.waitUntil(lambda: target.exists() and not view.jobs.is_busy)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(target), ""))
    view.open_file.click()
    qtbot.waitUntil(lambda: not view.jobs.is_busy)
    assert view.editor.toPlainText() == target.read_text(encoding="utf-8")


def test_switch_and_generate(studio_window, qtbot, monkeypatch):
    window = studio_window
    view = window._studio
    vault = MemoryStore()
    monkeypatch.setattr(providers, "default_env", lambda: {})
    monkeypatch.setattr(providers, "KeyringStore", lambda: vault)
    test_url = FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"]
    monkeypatch.setattr(providers, "_preset_address", lambda name: test_url + "/" + name)
    source = list(EXAMPLES.values())[1].replace("[120, 150]", "[90, 90]")
    transport = transport_returning(stream(json.dumps({"model": source})))
    client = providers.open_client
    monkeypatch.setattr(
        providers, "open_client", lambda profile, env: client(profile, env, transport)
    )

    def choose_flash():
        window._picker.populate()
        next(a for a in window._picker.actions() if a.text().startswith("qwen-flash")).trigger()

    choose_flash()
    dialog = window._providers
    assert dialog.isVisible() and QApplication.activeModalWidget() is None
    qtbot.waitUntil(lambda: not dialog.jobs.is_busy)
    assert dialog.model.currentText() == "qwen-flash"
    dialog.dismissed.emit()
    assert view.isVisible()
    view.provider.click()
    qtbot.waitUntil(lambda: not dialog.jobs.is_busy)
    assert dialog.listing.count() == 2
    assert dialog.address.text() == test_url + "/deepseek"
    assert dialog.model.currentText() == "deepseek-flash"
    dialog.choices["anthropic"].click()
    qtbot.waitUntil(lambda: not dialog.jobs.is_busy)
    assert dialog.address.text() == test_url + "/deepseek-anthropic"
    dialog.listing.setCurrentRow(1)
    qtbot.waitUntil(lambda: not dialog.jobs.is_busy)
    assert dialog.model.currentText() == "qwen-plus"
    assert dialog.address.text() == test_url + "/qwen"
    dialog.address.clear()
    if folder := os.environ.get("MATHAGENT_STUDIO_EVIDENCE"):
        Path(folder).mkdir(parents=True, exist_ok=True)
        dialog.address.setPlaceholderText("已隐藏服务地址")
        qtbot.wait(180)
        assert dialog.grab().save(str(Path(folder) / "provider.png"))
    dialog.save.click()
    qtbot.waitUntil(lambda: "HTTPS" in dialog.feedback.text())
    dialog.restore.click()
    assert dialog.address.text() == test_url + "/qwen"
    dialog.key.setText(FAKE_KEY)
    dialog.test.click()
    qtbot.waitUntil(lambda: "连接成功" in dialog.feedback.text())
    dialog.save.click()
    qtbot.waitUntil(lambda: view.connection.name == "qwen")
    choose_flash()
    assert view.isVisible() and view.connection.model == "qwen-flash"
    assert window._ai_view.connection == view.connection
    assert not any(FAKE_KEY in str(window._settings.value(k)) for k in window._settings.allKeys())
    transport = transport_returning(stream(json.dumps({"question": "两项资源各有多少？"})))
    view.prompt.setPlainText("帮我做生产计划。")
    view.send.click()
    qtbot.waitUntil(lambda: "两项资源各有多少" in view.chat.toPlainText())
    calls = []
    transport = transport_returning(stream(json.dumps({"model": source})), calls=calls)
    view.prompt.setPlainText("两项资源各90，甲乙消耗分别为2和1、1和2，最大化45甲+30乙，均非负。")
    view.send.click()
    record = wait_record(window, qtbot, 1)
    payload = json.loads(calls[0]["body"])
    assert payload["model"] == "qwen-flash"
    assert "帮我做生产计划" in payload["messages"][-1]["content"]
    assert view.builder.isVisible() and not view._followup
    capture(window, qtbot, "assistant")
    assert record.input_snapshot["provider"] == "qwen"
    assert view.editor.toPlainText() == source
    assert window._results_view._solution.objective == pytest.approx(2250)
    view.attach.setChecked(True)
    view.prompt.setPlainText("将第一条约束上限改为80。")
    view.send.click()
    window._cancel_button.click()
    assert "取消" in view.output.text()


def test_new_providers_share_protocol_not_credentials(studio_window, qtbot, monkeypatch):
    window = studio_window
    view = window._studio
    vault = MemoryStore()
    monkeypatch.setattr(providers, "default_env", lambda: {})
    monkeypatch.setattr(providers, "KeyringStore", lambda: vault)
    monkeypatch.setattr(providers, "_preset_address", lambda _: "")
    address = FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"]

    def settings():
        view.provider.click()
        dialog = window._providers
        assert isinstance(dialog, ProviderPanel) and dialog.isVisible()
        qtbot.waitUntil(lambda: not dialog.jobs.is_busy)
        return dialog

    created = []
    for i, protocol in enumerate(("openai", "openai", "anthropic")):
        dialog = settings()
        assert dialog.listing.count() == 2 + i
        dialog.add.click()
        assert dialog.name.isVisible() and not dialog.restore.isVisible()
        assert not dialog.key.text() and not dialog.address.text()
        assert not dialog.model.currentText()
        dialog.choices[protocol].click()
        assert dialog.choices[protocol].isChecked()
        if i == 2 and (folder := os.environ.get("MATHAGENT_STUDIO_EVIDENCE")):
            Path(folder).mkdir(parents=True, exist_ok=True)
            qtbot.wait(150)
            assert dialog.grab().save(str(Path(folder) / "new-provider.png"))
        dialog.save.click()
        assert "名称" in dialog.feedback.text()
        dialog.name.setText("实验室")
        if i:
            dialog.save.click()
            assert "名称已被使用" in dialog.feedback.text()
            dialog.name.setText(f"实验室 {i}")
        title = dialog.name.text()
        dialog.address.setText(address)
        dialog.model.setCurrentText(f"model-{i}")
        dialog.key.setText(FAKE_KEY + str(i))
        dialog.save.click()
        qtbot.waitUntil(lambda expected=title: view.connection.title == expected)
        connection = saved_connection(window._settings)
        assert connection == view.connection == window._ai_view.connection
        assert connection.protocol == protocol
        assert connection.label in view.provider.text()
        created.append(connection)
    assert len({c.account for c in created}) == 3
    for i, connection in enumerate(created):
        assert vault.get(connection.account) == FAKE_KEY + str(i)
    dialog = settings()
    assert dialog.listing.count() == 5
    assert dialog.choices["anthropic"].isChecked()
    dialog.listing.setCurrentRow(dialog.connections.index(created[0]))
    qtbot.waitUntil(lambda: not dialog.jobs.is_busy)
    assert dialog.choices["openai"].isChecked()
    assert dialog.name.text() == "实验室" and dialog.model.currentText() == "model-0"
    assert "已配置" in dialog.key.placeholderText() and not dialog.key.text()
    dialog.save.click()
    qtbot.waitUntil(lambda: view.connection == created[0])
    assert not any(FAKE_KEY in str(window._settings.value(k)) for k in window._settings.allKeys())
