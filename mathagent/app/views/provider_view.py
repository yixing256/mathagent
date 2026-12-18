"""Native provider chooser. Secrets only travel from the password field to a worker."""

from __future__ import annotations

import re
from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.app.views.navigation import Chevron
from mathagent.app.views.orbit import SkyBand
from mathagent.app.views.widgets import set_property
from mathagent.services.providers import (
    LEGACY,
    PRESETS,
    PROTOCOLS,
    Connection,
    ProviderState,
    configure_provider,
    inspect_provider,
    legacy_connections,
)


def saved_connection(settings: QSettings, name: str = "") -> Connection:
    if not name:
        name = str(settings.value("providers/active", "deepseek"))
    prefix = f"providers/{name}/"
    protocol = ""
    title = ""
    if re.fullmatch(r"custom-[0-9a-f]{32}", name):
        protocol = str(settings.value(prefix + "protocol", ""))
        title = str(settings.value(prefix + "title", "")).strip()
        if protocol not in PROTOCOLS or not title:
            return Connection("deepseek")
    elif name not in LEGACY and name.removesuffix("-anthropic") not in PRESETS:
        return Connection("deepseek")
    checks = settings.value(prefix + "toolChecks", [])
    return Connection(
        name,
        str(settings.value(prefix + "address", "")),
        str(settings.value(prefix + "model", "")),
        title,
        protocol,
        tuple(x for x in checks if isinstance(x, str)) if isinstance(checks, list) else (),
    )


def connections(settings: QSettings, legacy: tuple[str, ...] = ()) -> list[Connection]:
    active = saved_connection(settings)
    entries: list[Connection] = []
    for group in PRESETS:
        preferred = str(settings.value(f"providers/{group}/preferred", group))
        if preferred not in (group, group + "-anthropic"):
            preferred = group
        name = active.name if active.group == group else preferred
        entries.append(saved_connection(settings, name))
    settings.beginGroup("providers")
    stored = settings.childGroups()
    settings.endGroup()
    for key in dict.fromkeys([*stored, *legacy]):
        entry = saved_connection(settings, key)
        if entry.custom_protocol or key in LEGACY:
            entries.append(entry)
    return entries


def model_names(settings: QSettings, entry: Connection) -> list[str]:
    saved = settings.value(f"providers/{entry.name}/models", [])
    recent = [value for value in saved if isinstance(value, str)] if isinstance(saved, list) else []
    return list(dict.fromkeys(v for v in (*entry.models, entry.model, *recent) if v))


class ModelPicker(QMenu):
    """Choose a concrete model. Protocols belong to the provider editor."""

    chosen = Signal(object)
    manage = Signal()

    def __init__(self, settings: QSettings, parent: QWidget) -> None:
        super().__init__(parent)
        self.settings = settings
        self.setObjectName("modelSelection")
        self.setAccessibleName("选择 AI 模型")
        self.setToolTipsVisible(True)
        self.aboutToShow.connect(self.populate)

    def populate(self) -> None:
        self.clear()
        current = saved_connection(self.settings)
        header = QWidgetAction(self)
        panel = QWidget()
        panel.setMinimumWidth(298)
        row = QHBoxLayout(panel)
        row.setContentsMargins(12, 0, 6, 0)
        title = QLabel("选择 AI 模型")
        title.setObjectName("inspectorSection")
        row.addWidget(title)
        band = SkyBand()
        band.setFixedHeight(38)
        row.addWidget(band, 1)
        header.setDefaultWidget(panel)
        header.setEnabled(False)
        self.addAction(header)
        metrics = self.fontMetrics()
        for entry in connections(self.settings):
            models = model_names(self.settings, entry)
            if not models:
                continue
            self.addSeparator()
            for model in models:
                name = metrics.elidedText(model, Qt.TextElideMode.ElideMiddle, 185)
                provider = metrics.elidedText(entry.label, Qt.TextElideMode.ElideRight, 95)
                action = self.addAction(f"{name}\t{provider}".replace("&", "&&"))
                if name != model or provider != entry.label:
                    action.setToolTip(f"{model}    ·    {entry.label}")
                action.setCheckable(True)
                action.setChecked(
                    current.name == entry.name
                    and model == (current.model or current.profile.default_model)
                )
                action.setData(replace(entry, model=model))
                action.triggered.connect(lambda checked=False, a=action: self.chosen.emit(a.data()))
        self.addSeparator()
        self.addAction("管理模型与供应商", self.manage.emit)


class ProviderPanel(QFrame):
    activated = Signal(object)
    dismissed = Signal()

    def __init__(self, settings: QSettings, parent: QWidget) -> None:
        super().__init__(parent)
        self.settings = settings
        self._environment_key = False
        self._preset = ""
        self._configured_address = ""
        self.active = saved_connection(settings)
        self.connection = self.active
        self.connections: list[Connection] = []
        self.setObjectName("providerPanel")
        self.setMinimumSize(746, 432)
        self.jobs = WorkbenchJobs(self)
        self.jobs.failed.connect(self._error)
        self.jobs.busyChanged.connect(self._busy)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 20, 26, 20)
        heading = QLabel("模型与供应商")
        heading.setObjectName("startHeading")
        top = QHBoxLayout()
        self.cancel = Chevron()
        self.cancel.setAccessibleName("返回上一页")
        self.cancel.setToolTip("返回上一页    Alt+Left")
        top.addWidget(self.cancel)
        top.addWidget(heading)
        top.addStretch()
        outer.addLayout(top)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("查找供应商")
        self.filter.setAccessibleName("查找供应商")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._filter)
        outer.addSpacing(10)
        row = QHBoxLayout()
        outer.addLayout(row, 1)
        row.setSpacing(32)
        sidebar = QVBoxLayout()
        sidebar.setSpacing(10)
        row.addLayout(sidebar)
        self.add = QPushButton("新建供应商")
        self.add.setObjectName("addProvider")
        self.add.clicked.connect(self._new)
        sidebar.addWidget(self.add)
        self.listing = QListWidget()
        self.listing.setFixedWidth(202)
        self.listing.setAccessibleName("选择供应商")
        sidebar.addWidget(self.filter)
        self.no_match = QLabel("未找到匹配的供应商")
        self.no_match.setObjectName("sheetHint")
        self.no_match.hide()
        sidebar.addWidget(self.no_match)
        sidebar.addWidget(self.listing)
        layout = QVBoxLayout()
        layout.setSpacing(14)
        form_area = QWidget()
        form_area.setMaximumWidth(740)
        form_area.setLayout(layout)
        layout.setContentsMargins(0, 0, 0, 0)
        row.addWidget(form_area, 4)
        row.addStretch(1)
        section = QHBoxLayout()
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setObjectName("panelHeading")
        section.addWidget(self.title, 1)
        self.restore = QPushButton("恢复预设")
        self.restore.setObjectName("quietAction")
        self.restore.clicked.connect(self._restore)
        section.addWidget(self.restore)
        layout.addLayout(section)
        self.form = QFormLayout()
        self.form.setSpacing(13)
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.name.setPlaceholderText("为这组配置命名")
        self.form.addRow("供应商名称", self.name)
        self.protocols = QButtonGroup(self)
        choices = QHBoxLayout()
        choices.setSpacing(6)
        self.choices: dict[str, QPushButton] = {}
        for protocol, label in PROTOCOLS.items():
            action = QPushButton(label)
            action.setObjectName("protocolChoice")
            action.setCheckable(True)
            action.clicked.connect(lambda checked=False, p=protocol: self._protocol(p))
            self.protocols.addButton(action)
            self.choices[protocol] = action
            choices.addWidget(action)
        self.form.addRow("请求协议", choices)
        self.address = QLineEdit()
        self.address.setPlaceholderText("HTTPS 基础地址或完整接口地址")
        self.address.textChanged.connect(self._key_hint)
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.model.lineEdit().setPlaceholderText("填写服务商提供的模型 ID")
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.form.addRow("服务地址", self.address)
        self.form.addRow("模型名称", self.model)
        self.form.addRow("API 密钥", self.key)
        layout.addLayout(self.form)
        self.hint = QLabel()
        self.hint.setObjectName("sheetHint")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setObjectName("sheetMeta")
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        self.test = QPushButton("测试连接")
        self.test.setToolTip("向当前地址发送一次简短请求，检查模型是否可用")
        self.probe = QPushButton("检测工具调用")
        self.probe.setToolTip(
            "向所选模型发送两次简短测试，不含工程数据。通过后保存以启用分析工具。"
        )
        self.stop = QPushButton("停止检测")
        self.stop.hide()
        self.save = QPushButton("保存并启用")
        self.save.setObjectName("focalAction")
        self.cancel.clicked.connect(self.dismissed.emit)
        self.test.clicked.connect(lambda: self._submit(True))
        self.probe.clicked.connect(lambda: self._submit(True, check_tools=True))
        self.stop.clicked.connect(self._cancel_test)
        self.save.clicked.connect(lambda: self._submit(False))
        actions.addWidget(self.test)
        actions.addWidget(self.probe)
        actions.addWidget(self.stop)
        actions.addStretch()
        actions.addWidget(self.save)
        layout.addLayout(actions)
        layout.addStretch()
        self.listing.currentRowChanged.connect(self._select)
        self.model.currentTextChanged.connect(self._check_status)
        self.address.textChanged.connect(self._check_status)
        self._requested: Connection | None = None

    def _check_status(self) -> None:
        selected = replace(
            self.connection,
            address=self.address.text().strip().rstrip("/"),
            model=self.model.currentText().strip(),
        )
        passed = selected.tool_check_id in selected.tool_checks
        self.probe.setText("工具已验证 · 重测" if passed else "检测工具调用")

    def _cancel_test(self) -> None:
        if self.jobs.cancel():
            self.feedback.setText("已停止检测")

    def _filter(self, text: str) -> None:
        needle = text.strip().casefold()
        found = False
        for row in range(self.listing.count()):
            item = self.listing.item(row)
            item.setHidden(needle not in item.toolTip().casefold())
            found |= not item.isHidden()
        self.no_match.setVisible(bool(needle) and not found)

    def refresh(self, requested: Connection | None = None) -> None:
        self.leave()
        self.filter.clear()
        self.feedback.setText("正在读取供应商列表…")
        self._requested = requested
        self.active = saved_connection(self.settings)
        self.listing.clear()
        self.connections.clear()
        self.jobs.start(lambda _: legacy_connections(), self._populate)

    def _populate(self, legacy: list[str]) -> None:
        self.connections = connections(self.settings, tuple(legacy))
        current = 0
        for index, entry in enumerate(self.connections):
            text = self.listing.fontMetrics().elidedText(
                entry.label, Qt.TextElideMode.ElideRight, 120
            )
            if entry.name == (self._requested or self.active).name:
                current = index
            if entry.name == self.active.name and self.settings.contains("providers/active"):
                text += "   · 当前"
            item = QListWidgetItem(text)
            item.setToolTip(entry.label + " · " + PROTOCOLS[entry.protocol])
            self.listing.addItem(item)
        self.listing.setCurrentRow(current)
        self._filter(self.filter.text())

    def _new(self) -> None:
        self.listing.setCurrentRow(-1)
        self._edit(Connection("custom-" + uuid4().hex, custom_protocol="openai"))
        self.name.setFocus()

    def _select(self, index: int) -> None:
        if index >= 0:
            self._edit(self._requested or self.connections[index])
            self._requested = None

    def _protocol(self, protocol: str) -> None:
        if self.connection.protocol == protocol:
            return
        if self.connection.custom_protocol:
            self.connection = replace(self.connection, custom_protocol=protocol)
            self._check_status()
            self._configured_address = ""
            self._key_hint()
            self._hint()
            self.feedback.setText("已切换请求协议，请核对服务地址与密钥。")
            return
        name = self.connection.group + ("-anthropic" if protocol == "anthropic" else "")
        self._edit(saved_connection(self.settings, name))

    def _edit(self, connection: Connection) -> None:
        self.jobs.cancel()
        set_property(self.feedback, "state", "")
        self.connection = connection
        self._environment_key = False
        self._configured_address = ""
        self._preset = ""
        self.name.setText(connection.title)
        self.form.setRowVisible(self.name, bool(connection.custom_protocol))
        self.title.setText("编辑供应商" if connection.title else connection.label)
        self.choices[connection.protocol].setChecked(True)
        self.restore.setVisible(connection.group in PRESETS)
        self.key.clear()
        self.address.setReadOnly(False)
        self.model.clear()
        self.model.clearEditText()
        self.model.addItems(model_names(self.settings, connection))
        if connection.model:
            self.model.setCurrentText(connection.model)
        self.address.setText(connection.address)
        self._key_hint()
        self._hint()
        if connection.custom_protocol and not connection.title:
            self._busy(False)
            self.feedback.setText("填写名称、地址、模型和密钥后即可启用。")
            return
        self.feedback.setText("正在检查本机配置…")
        self.jobs.start(lambda _: inspect_provider(connection), self._loaded)

    def _hint(self) -> None:
        path = "/chat/completions" if self.connection.protocol == "openai" else "/v1/messages"
        self.hint.setText(T.PROVIDER_HINT.format(path=path))

    def _key_hint(self) -> None:
        current = self.address.text().strip().rstrip("/")
        if self._environment_key:
            hint = "已配置 · 环境变量"
        elif current and current == self._configured_address:
            hint = "已配置 · 留空沿用当前密钥"
        else:
            hint = "输入 API 密钥"
        self.key.setPlaceholderText(hint)

    def _restore(self) -> None:
        self.address.setText(self._preset)
        self.model.setCurrentIndex(0)
        self.model.setCurrentText(self.connection.models[0])
        self.key.clear()
        self.feedback.setText("已填入官方预设，保存后生效。")

    def _loaded(self, state: ProviderState) -> None:
        self._environment_key = state.environment_key
        self._configured_address = state.connection.address if state.configured else ""
        self._preset = state.preset_address
        self.restore.setEnabled(bool(self._preset) and not state.environment_url)
        self.address.setText(state.connection.address)
        self.address.setReadOnly(state.environment_url)
        self.model.setCurrentText(state.connection.model)
        self.key.setEnabled(not state.environment_key)
        self._key_hint()
        if state.configured:
            self.feedback.setText("密钥已配置")
        elif self._preset and self._preset == state.connection.address:
            region = "（北京）" if self.connection.group == "qwen" else ""
            self.feedback.setText(f"已填入官方预设{region}，请输入 API 密钥。")
        else:
            self.feedback.setText("请填写模型服务信息")

    def _busy(self, busy: bool) -> None:
        for field in (
            self.test,
            self.probe,
            self.save,
            self.model,
            self.address,
            self.key,
            self.listing,
            self.name,
            self.add,
        ):
            field.setEnabled(not busy)
        self.restore.setEnabled(not busy and bool(self._preset) and not self.address.isReadOnly())
        for action in self.choices.values():
            action.setEnabled(not busy and self.connection.name not in LEGACY)
        if not busy:
            self.stop.hide()
            self.key.setEnabled(not self._environment_key)

    def _error(self, message: str) -> None:
        set_property(self.feedback, "state", "bad")
        self.feedback.setText(message)

    def _submit(self, test: bool, *, check_tools: bool = False) -> None:
        title = self.name.text().strip()
        if self.connection.custom_protocol and not title:
            self._error("请填写供应商名称")
            self.name.setFocus()
            return
        if any(
            c.name != self.connection.name and c.label.casefold() == title.casefold()
            for c in self.connections
        ):
            self._error("名称已被使用，请为这组配置换个名称")
            return
        connection = replace(
            self.connection,
            title=title,
            address=self.address.text().strip().rstrip("/"),
            model=self.model.currentText().strip(),
        )
        secret = self.key.text().strip()
        set_property(self.feedback, "state", "")
        if check_tools:
            self.feedback.setText("正在检测工具调用和结果回传，不发送工程数据…")
        else:
            self.feedback.setText("正在测试连接…" if test else "正在保存…")

        def tested(result: Connection) -> None:
            if check_tools:
                self.connection = result
                self._check_status()
                self.feedback.setText("工具调用和结果回传均已验证，保存并启用后生效。")
            else:
                self.feedback.setText("连接成功 · 已收到模型回复")

        self.jobs.start(
            lambda stop: configure_provider(
                connection, secret, test, stop, check_tools=check_tools
            ),
            tested if test else self.activate,
        )
        self.stop.setVisible(test)

    def activate(self, connection: Connection) -> None:
        self.key.clear()
        prefix = f"providers/{connection.name}/"
        if connection.custom_protocol:
            self.settings.setValue(prefix + "title", connection.title)
            self.settings.setValue(prefix + "protocol", connection.custom_protocol)
        elif connection.group in PRESETS:
            self.settings.setValue(f"providers/{connection.group}/preferred", connection.name)
        recent = model_names(self.settings, connection)
        self.settings.setValue(prefix + "models", recent[:30])
        self.settings.setValue(prefix + "model", connection.model)
        self.settings.setValue(prefix + "address", connection.address)
        self.settings.setValue(prefix + "toolChecks", list(connection.tool_checks))
        self.settings.setValue("providers/active", connection.name)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self._error("保存设置失败，请检查本机配置的写入权限")
            return
        self.activated.emit(connection)

    def leave(self) -> None:
        self.jobs.cancel()
        self.key.clear()
