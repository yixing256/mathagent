"""Transient activity, editable physical parameters and the studio proposal workflow."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.script_editor import button, label
from mathagent.core.contracts import JsonObject
from mathagent.services.control_skills import SKILLS, Skill
from mathagent.services.model_script import ScriptModel
from mathagent.services.model_templates.blueprint import Blueprint, read_blueprint
from mathagent.services.script_assistant import generate_script

if TYPE_CHECKING:
    from mathagent.app.views.studio import Studio


class RunTrace(QWidget):
    changed = Signal(int, str, str)

    def __init__(self, secondary: QWidget | None = None) -> None:
        super().__init__()
        self.ticket = 0
        self.steps: list[str] = []
        self.thought = ""
        self.caption = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.toggle = button("", self._toggle, "providerButton")
        self.toggle.setCheckable(True)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName("本次工作步骤与模型思考")
        self.details.setMinimumHeight(78)
        self.details.setMaximumHeight(145)
        row = QHBoxLayout()
        row.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        row.addStretch()
        if secondary is not None:
            row.addWidget(secondary)
        layout.addLayout(row)
        layout.addWidget(self.details)
        self.changed.connect(self.receive)
        self.clear()

    def clear(self) -> None:
        self.ticket += 1
        self.steps.clear()
        self.thought = ""
        self.details.clear()
        self.toggle.hide()
        self.details.hide()
        self.hide()

    def _toggle(self) -> None:
        opened = self.toggle.isChecked()
        self.details.setVisible(opened)
        self.toggle.setText(self.caption + ("  ·  收起" if opened else "  ·  展开"))

    def begin(self, step: str) -> int:
        self.clear()
        self.toggle.setChecked(True)
        self.toggle.show()
        self.show()
        self.receive(self.ticket, step, "")
        return self.ticket

    def receive(self, ticket: int, step: str, thought: str) -> None:
        if ticket != self.ticket:
            return
        if step:
            self.steps.append(step)
        if thought:
            self.thought = thought
        self.caption = "模型思考中" if thought else "工作中"
        text = "\n".join(self.steps)
        if self.thought:
            text += "\n\n模型思考 · 服务商返回\n" + self.thought
        self.details.setPlainText(text)
        scroll = self.details.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        self._toggle()

    def finish(self, status: str) -> None:
        self.receive(self.ticket, status, "")
        self.ticket += 1
        self.caption = "模型思考" if self.thought else "工作步骤"
        self.toggle.setChecked(False)
        self._toggle()


class ControlEditor(QFrame):
    applied = Signal(object)
    back = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[str, QLineEdit] = {}
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(12, 10, 12, 12)
        self.title = label("", "fieldTitle")
        self.root.addWidget(self.title)
        hint = label(T.CONTROL_FORM_HINT, "sheetHint")
        hint.setWordWrap(True)
        self.root.addWidget(hint)
        tabs = QHBoxLayout()
        self.basic = button("目标与控制", lambda: self._page(0), "sheetMode")
        self.physical = button("对象参数", lambda: self._page(1), "sheetMode")
        for tab in (self.basic, self.physical):
            tab.setCheckable(True)
            tabs.addWidget(tab)
        self.root.addLayout(tabs)
        self.pages = QStackedWidget()
        self.root.addWidget(self.pages)
        self.error = label("", "studioMessage")
        self.error.setProperty("state", "bad")
        self.error.setWordWrap(True)
        self.root.addWidget(self.error)
        row = QHBoxLayout()
        row.addWidget(button("返回对话", self.back.emit))
        self.apply = button("应用并运行", self._submit, "focalAction")
        row.addWidget(self.apply)
        self.root.addLayout(row)
        self.root.addStretch()

    def populate(self, skill: Skill, values: JsonObject) -> None:
        self.skill = skill
        self.title.setText(skill.title + " PID")
        self.entries.clear()
        self.error.clear()
        while self.pages.count():
            old = self.pages.widget(0)
            self.pages.removeWidget(old)
            old.deleteLater()
        rows = []
        for _ in range(2):
            form = QWidget()
            form.setObjectName("taskSheet")
            layout = QFormLayout(form)
            layout.setContentsMargins(0, 4, 0, 4)
            layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            self.pages.addWidget(form)
            rows.append(layout)
        for key, spec in skill.fields.items():
            entry = QLineEdit()
            entry.textChanged.connect(self.error.clear)
            entry.setAccessibleName(spec.label)
            entry.setMinimumWidth(74)
            entry.setPlaceholderText(f"{spec.default:g}")
            entry.setToolTip(
                f"{spec.label} · 留空用示例 {spec.default:g}"
                f" · 范围 {spec.minimum:g} 至 {spec.maximum:g}"
            )
            if key in values:
                entry.setText(str(values[key]))
            self.entries[key] = entry
            page = (
                0
                if key
                in {"target", "voltage", "flow", "ambient", "kp", "ki", "kd", "dt", "duration"}
                else 1
            )
            rows[page].addRow(spec.label, entry)
        self._page(0)

    def _page(self, index: int) -> None:
        self.basic.setChecked(index == 0)
        self.physical.setChecked(index == 1)
        self.pages.setCurrentIndex(index)

    def _submit(self) -> None:
        self.error.clear()
        self.applied.emit(
            {k: e.text().strip() for k, e in self.entries.items() if e.text().strip()}
        )

    def show_error(self, message: str) -> None:
        self.error.setText(message)
        for key, spec in self.skill.fields.items():
            if message.startswith(spec.label):
                entry = self.entries[key]
                self._page(self.pages.indexOf(entry.parentWidget()))
                entry.setFocus()
                entry.selectAll()
                break


class SampleEditor(QFrame):
    applied = Signal(object)
    back = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("assistantPane")
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.addWidget(label("两列数据拟合", "fieldTitle"))
        self.curve = QComboBox()
        self.curve.setAccessibleName("拟合类型")
        self.curve.addItems(["直线", "二次多项式"])
        root.addWidget(self.curve)
        hint = label(T.SAMPLE_HINT, "sheetHint")
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.data = QPlainTextEdit()
        self.data.setAccessibleName("粘贴两列样本")
        self.data.setPlaceholderText("x, y\n1, 3\n2, 5\n3, 7")
        self.data.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        root.addWidget(self.data, 1)
        self.error = label("", "studioMessage")
        self.error.setWordWrap(True)
        self.error.setProperty("state", "bad")
        root.addWidget(self.error)
        self.data.textChanged.connect(self.error.clear)
        self.curve.currentIndexChanged.connect(self.error.clear)
        row = QHBoxLayout()
        row.addWidget(button("返回对话", self.back.emit))
        self.apply = button("拟合并运行", self._submit, "focalAction")
        row.addWidget(self.apply)
        root.addLayout(row)

    def _submit(self) -> None:
        self.error.clear()
        self.applied.emit({"curve": self.curve.currentText(), "samples": self.data.toPlainText()})


def skill_info(snapshot: JsonObject) -> tuple[Skill | None, JsonObject]:
    skill = SKILLS.get(str(snapshot.get("skill", "")))
    values = snapshot.get("specified")
    return skill, values if isinstance(values, dict) else {}


def generate(
    view: Studio, form: JsonObject | None = None, *, samples: JsonObject | None = None
) -> None:
    if view._busy:
        return
    view._flush_edit()
    editing = form is not None
    current = view.editor.toPlainText()
    linked = view.snapshot.get("script") == current and view.control_enabled
    skill, values = skill_info(view.snapshot) if linked else (None, {})
    if editing and not skill:
        view.control_form.error.setText("文档已修改，请返回对话后重新建模。")
        return
    view._last_input = "更新参数表" if editing else view.prompt.toPlainText().strip()
    if samples is not None:
        view._last_input = "使用粘贴数据做" + str(samples["curve"]) + "拟合"
    if not view._last_input:
        view.feedback.setText("写下需要建模或调整的问题。")
        view.prompt.setFocus()
        return
    local_form = editing or samples is not None
    sentence = view._last_input if local_form else view._followup + view._last_input
    view._last_request = sentence
    source = current if view.attach.isChecked() and not local_form else ""
    connection = view.connection
    view._ai_pending = True
    view._message("我", view._last_input)
    if not local_form:
        view.remember_question(view._last_input)
        view.prompt.clear()
    view.feedback.setText("正在生成模型…")
    view.log("正在检查建模需求，可取消任务。")
    ticket = view.trace.begin("读取建模需求")
    emit = view.trace.changed.emit

    def build(stop: Callable[[], bool]) -> tuple[ScriptModel, JsonObject, Blueprint]:
        draft, snapshot = generate_script(
            connection,
            sentence,
            source,
            stop,
            previous=skill.name if skill else "",
            supplied=form if editing else values,
            from_form=editing,
            samples=samples,
            progress=lambda step: emit(ticket, step, ""),
            thinking=lambda text: emit(ticket, "", text),
        )
        return draft, snapshot, read_blueprint(draft)

    def accepted(result: tuple[ScriptModel, JsonObject, Blueprint]) -> None:
        draft, snapshot, sheet = result
        chosen, specified = skill_info(snapshot)
        if (
            source
            or (skill and chosen == skill)
            or (samples is not None and view.snapshot.get("skill") == "fit_samples")
        ):
            snapshot["parent_revision_id"] = view.snapshot.get("revision_id")
        fit = snapshot.get("skill") == "fit_samples"
        title = str(snapshot["curve"]) + "拟合" if fit else "AI 模型"
        editing_next = view.prompt.hasFocus()
        previous = current, view._name, view.snapshot.copy()
        view.load(draft.source, chosen.title + " PID" if chosen else title, snapshot)
        view._install_sheet(sheet)
        if editing_next:
            view.prompt.setFocus()
        if current and current != draft.source:
            view._previous = previous
            view.key_hint.hide()
            view.revert.show()
        if chosen:
            title = (
                "本机技能"
                if snapshot.get("provider") == "local"
                else connection.model + " · 本机技能"
            )
            target = specified.get("target", chosen.fields["target"].default)
            summary = f"{chosen.title} PID · {target} {chosen.unit}\n{chosen.equation}"
            if len(specified) < len(chosen.fields):
                summary += "\n" + T.CONTROL_ASSUMPTION
            if "target" not in specified:
                summary += (
                    "\n实际"
                    + chosen.fields["target"].label.split(" ")[0]
                    + "是多少？直接回复数字即可。"
                )
            view._message(title, summary)
        elif fit:
            view.sample_form.curve.setCurrentText(str(snapshot["curve"]))
            note = str(snapshot.get("assumptions", "已使用输入样本。"))
            sender = (
                "本机技能"
                if snapshot.get("provider") == "local"
                else connection.model + " · 本机技能"
            )
            view._message(sender, title + " · " + sheet.fields["formula"] + "\n" + note)
        else:
            summary = str(snapshot.get("assumptions", ""))
            view._message(
                connection.model or connection.label,
                ("试算假设 · " + summary + "\n" if summary else "") + T.REMOTE_PROGRESS,
            )
        view.feedback.setText(T.CONTROL_PROGRESS)
        view.trace.receive(ticket, "已通过检查，提交本机求解", "")
        view._ai_pending = False
        view.solving_proposal = True
        view._accept(draft, True)

    view.jobs.start(build, accepted)
