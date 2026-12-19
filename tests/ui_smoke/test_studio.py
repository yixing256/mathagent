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

from tests.contract.helpers import FAKE_ENV, FAKE_KEY, read_fixture, transport_returning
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


@pytest.mark.parametrize("approve", [True, False, None])
def test_review_attached_edit(studio_window, qtbot, monkeypatch, approve):
    w = studio_window
    studio = w._studio
    source = list(EXAMPLES.values())[1]
    studio.load(source, "生产", named=True)
    current = w.docs.book.current
    bound = 100 if approve is not None else -1
    changed = source.replace("120, 150", f"{bound}, 150")
    from dataclasses import replace

    from mathagent.ai.client import LLMClient
    from mathagent.ai.profiles import OPENAI_COMPATIBLE
    from PySide6.QtWidgets import QDialog, QPlainTextEdit

    calls = []
    client = LLMClient(
        replace(OPENAI_COMPATIBLE, default_model="fixture"),
        transport_returning(stream(json.dumps({"model": changed})), calls=calls),
        FAKE_ENV,
    )
    monkeypatch.setattr("mathagent.services.script_assistant.provider_client", lambda _: client)
    previews = []

    def confirm(dialog):
        assert studio.editor.toPlainText() == source and w._run_count == 0
        dialog.show()
        previews.append(dialog.findChild(QPlainTextEdit).toPlainText())
        if folder := os.getenv("MATHAGENT_STUDIO_EVIDENCE"):
            assert dialog.grab().save(str(Path(folder) / "confirm-edit.png"))
        caption = "应用并运行" if approve else "保留原模型"
        next(b for b in dialog.findChildren(QPushButton) if b.text() == caption).click()
        return dialog.result()

    monkeypatch.setattr(QDialog, "exec", confirm)
    studio.attach.setChecked(True)
    studio.prompt.setPlainText(f"将第一条约束上限改为{bound}")
    studio.send.click()
    qtbot.waitUntil(lambda: not studio.jobs.is_busy)
    if approve is None:
        assert not previews and not w._run_count and current.source == source
        assert "无可行解" in studio.output.text()
        return
    assert "试算结果" in previews[0] and "2750" in previews[0]
    assert "100, 150" in previews[0] and not studio.attach.isChecked()
    assert source in json.loads(json.loads(calls[0]["body"])["messages"][-1]["content"])["当前模型"]
    if approve:
        wait_record(w, qtbot, 1)
        assert current.source == changed
        studio.revert.click()
    assert w.docs.book.current is current and len(w.docs.book.models) == 1
    assert current.source == studio.editor.toPlainText() == source
    assert w._run_count == int(approve)


def test_five_variable_result_panel(studio_window, qtbot):
    w = studio_window
    v = w._studio
    v.load(
        """kind = "nonlinear"
direction = "min"
objective = "(p1-23.5462185)**2 + (p2-9.45378151)**2 + (t-78.2492177)**2 + (r-0.02)**2 + (s-20)**2"
[variables]
p1 = [23.5462185, 1, 30]
p2 = [9.45378151, 1, 30]
t = [78.2492177, 0, 100]
r = [0.02, 0, 1]
s = [20, 0, 20]""",
        "五变量结果校验",
    )
    v.execute.click()
    wait_record(w, qtbot, 1)
    assert v.bars.isVisible()
    assert v.bars._series.labels == ("p1", "p2", "t", "r", "s")
    assert v.bars._series.values == pytest.approx([23.5462185, 9.45378151, 78.2492177, 0.02, 20])
    capture(w, qtbot, "five-bars")


def test_infeasible_feedback(studio_window, qtbot):
    w = studio_window
    view = w._studio
    view.load(list(EXAMPLES.values())[1].replace("120, 150", "-1, 150"), "冲突约束")
    view.execute.click()
    wait_record(w, qtbot, 1)
    for label in (view.output, w._results_view._message, w._results_view._pill):
        assert "无可行解" in label.text()
        assert "infeasible" not in label.text().lower()
        assert "HiGHS" not in label.text()
        assert label.property("state") != "bad"
    assert "约束" in view.output.text()


def test_dialog_choices(studio_window):
    from PySide6.QtWidgets import QMessageBox

    box = QMessageBox(studio_window)
    buttons = QMessageBox.StandardButton
    box.setStandardButtons(
        buttons.Yes | buttons.No | buttons.Cancel | buttons.Save | buttons.Discard
    )
    for button in box.buttons():
        assert any("\u4e00" <= c <= "\u9fff" for c in button.text()), button.text()


def test_thinking_in_workbench(studio_window, qtbot, monkeypatch):
    window = studio_window
    view = window._studio
    connection = providers.Connection(
        "deepseek", FAKE_ENV["MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"], "deepseek-flash"
    )
    monkeypatch.setattr(providers, "default_env", lambda: {})
    client = providers.provider_client(connection, MemoryStore({connection.account: FAKE_KEY}))
    client.transport = transport_returning(read_fixture("openai_thinking.sse"))
    monkeypatch.setattr("mathagent.services.script_assistant.provider_client", lambda _: client)
    window._use_connection(connection)
    view.prompt.setPlainText("模拟有刷驱动器到 1250 转")
    view.send.click()
    record = wait_record(window, qtbot, 1)
    view.trace.toggle.click()
    assert view.trace.details.isVisible()
    assert "选择直流模型" in view.trace.details.toPlainText()
    assert "选择直流模型" not in str(record.input_snapshot) + view.chat.toPlainText()
    capture(window, qtbot, "thinking")
    monkeypatch.setattr("mathagent.app.views.ai_view.provider_client", lambda _: client)
    client.transport = transport_returning(
        'data: {"choices":[{"delta":{"reasoning_content":"检查误差。"}}]}\n\n'
        + stream("已接近目标")
    )
    panel = window._ai_view
    window._switch_pane("ai")
    with qtbot.waitSignal(panel.stopped, timeout=5000):
        panel._send.click()
    assert "检查误差" in panel.trace.details.toPlainText()
    assert panel._answer.toPlainText() == "已接近目标"
    assert "检查误差" not in str(window._store.load_run(record.run_id).explanations)


def test_one_sentence_motor_pid(studio_window, qtbot, monkeypatch):
    window = studio_window
    view = window._studio
    monkeypatch.setattr(
        "mathagent.services.script_assistant.provider_client",
        lambda _: pytest.fail("本机技能不得发出网络请求"),
    )
    capture(window, qtbot, "start")
    for action in view.welcome.findChildren(QPushButton):
        action.click()
        assert view.prompt.toPlainText() == action.text()
    view.prompt.setPlainText("我要建一个电机的pid")
    view.send.click()
    first = wait_record(window, qtbot, 1)
    assert first.input_snapshot["skill"] == "motor_pid"
    assert "示例" in view.chat.toPlainText()
    assert "本机 MCP" in view.trace.details.toPlainText()
    assert view.active.model.target == pytest.approx(1500)
    assert window._results_view._solution.output[-1] == pytest.approx(1500, abs=0.01)
    assert view.parameters.isVisible()
    capture(window, qtbot, "motor")
    view.trace.toggle.click()
    capture(window, qtbot, "steps")
    assert view.send.mapTo(window, view.send.rect().bottomRight()).y() < window.height()
    view.parameters.click()
    form = view.control_form
    assert form.isVisible()
    form.physical.click()
    assert form.entries["r"].isVisible()
    form.entries["r"].setText("1.8")
    capture(window, qtbot, "physical")
    form.basic.click()
    form.entries["target"].setText("1200")
    form.entries["voltage"].setText("-12")
    form.apply.click()
    qtbot.waitUntil(lambda: "电压" in form.error.text())
    assert view.active.model.target == pytest.approx(1500)
    capture(window, qtbot, "parameter-error")
    assert form.apply.mapTo(window, form.apply.rect().bottomRight()).y() < window.height()
    form.entries["voltage"].setText("24 V")
    form.entries["dt"].setText("1 ms")
    assert not form.error.text()
    capture(window, qtbot, "parameters")
    window._run_current()
    second = wait_record(window, qtbot, 2)
    assert second.input_snapshot["parent_revision_id"] == first.input_snapshot["revision_id"]
    assert view.active.model.target == pytest.approx(1200)
    view.prompt.setPlainText("目标改成1800转，Kp=0.02")
    view.send.click()
    third = wait_record(window, qtbot, 3)
    assert third.input_snapshot["specified"] == {
        "voltage": 24,
        "kp": 0.02,
        "target": 1800,
        "r": 1.8,
        "dt": 0.001,
    }
    assert view.active.model.limits[1] == pytest.approx(24)
    assert "1800" in view.chat.toPlainText()
    view.prompt.setPlainText("改为6000")
    view.send.click()
    wait_record(window, qtbot, 4)
    assert "稳态范围" in view.chat.toPlainText()
    view.clear_chat.click()
    assert not view.parameters.isVisible() and not view.trace.isVisible()
    assert view.welcome.isVisible()


def test_paste_samples(studio_window, qtbot, monkeypatch):
    window = studio_window
    view = window._studio
    monkeypatch.setattr(
        "mathagent.services.script_assistant.provider_client",
        lambda _: pytest.fail("粘贴样本不应使用网络"),
    )
    view.prompt.setPlainText("我要做一个二次拟合")
    view.send.click()
    record = wait_record(window, qtbot, 1)
    assert "合成" in record.input_snapshot["assumptions"]
    view.paste_samples.click()
    form = view.sample_form
    assert form.isVisible()
    assert form.curve.currentText() == "二次多项式"
    form.data.setPlainText("x\ty\n1\t2\n2\t\n3\t6")
    form.apply.click()
    qtbot.waitUntil(lambda: "第 3 行" in form.error.text())
    assert view.editor.toPlainText() == record.input_snapshot["script"]
    form.data.setPlainText("x\ty\n1\t3\n2\t5\n3\t7\n4\t9")
    form.curve.setCurrentIndex(0)
    assert not form.error.text()
    assert "第 3 行" not in view.output.text()
    capture(window, qtbot, "samples")
    window._run_current()
    record = wait_record(window, qtbot, 2)
    assert "assumptions" not in record.input_snapshot
    assert window._results_view._solution.parameters == pytest.approx({"a": 2, "b": 1})
    assert "输入样本" in view.editor.toPlainText()
    view.clear_chat.click()
    assert not form.data.toPlainText()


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
