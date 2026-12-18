"""Navigation and the user-facing project file lifecycle."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.app.views.navigation import Chevron
from mathagent.core.book import Book, Draft, family
from mathagent.core.contracts import JsonObject
from mathagent.core.dynamic_types import DynamicModel, TimeResponse
from mathagent.core.lp_types import Problem
from mathagent.services.documents import dynamic_source, linear_request, linear_source, undo_source
from mathagent.services.model_script import parse_script
from mathagent.services.project_file import ProjectFile
from mathagent.services.solve_service import SolveRequest

if TYPE_CHECKING:
    from mathagent.app.workspace_window import WorkspaceWindow

Location = tuple[str, int, str, str]
FILTER = "MathAgent 工程 (*.mathagent)"


class Documents(QObject):
    def __init__(self, window: WorkspaceWindow) -> None:
        super().__init__(window)
        self.w = window
        self.book = Book()
        self.owners: dict[str, str] = {}
        self.bound: dict[str, tuple[str, int]] = {}
        self.responses: dict[tuple[str, int], TimeResponse] = {}
        self.muted = False
        self.visiting = False
        self.undo: tuple[Draft, Draft] | None = None
        self.edit_serial = 0
        self.incomplete: set[str] = set()
        self.dirty = False
        self.jobs = WorkbenchJobs(self)
        self.jobs.failed.connect(self.error)
        self.jobs.busyChanged.connect(self.busy)
        self.picker = QComboBox()
        self.picker.setAccessibleName("当前数学模型")
        self.picker.setMinimumWidth(148)
        self.picker.setMaximumWidth(230)
        self.picker.setPlaceholderText("选择数学模型")
        self.picker.activated.connect(lambda _: self.select(str(self.picker.currentData())))
        self.picker.installEventFilter(self)
        for label, shortcut, callback in [
            ("重命名模型", "F2", self.rename),
            ("创建模型副本", "Ctrl+Shift+D", self.duplicate),
            ("撤销参数恢复", "", self.rollback),
            ("保存工程", "Ctrl+S", self.save),
            ("工程另存为…", "Ctrl+Shift+S", self.save_as),
        ]:
            action = window._project_menu.addAction(label)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(lambda checked=False, fn=callback: fn())
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel("模型与运行")
        self.tree.setMinimumWidth(165)
        self.tree.setMaximumWidth(275)
        self.tree.itemClicked.connect(self.tree_click)
        self.tree.itemDoubleClicked.connect(self.tree_rename)
        self.tree.setAccessibleName("按模型查看历史运行")
        self.tree.setUniformRowHeights(True)
        self.tree.setExpandsOnDoubleClick(False)
        self.nodes: dict[str, QTreeWidgetItem] = {}
        self.tree_job = WorkbenchJobs(self)
        self.tree_job.failed.connect(self.error)
        self.stack: list[Location] = []
        self.index = -1
        bar = window.menuBar()
        controls = QWidget(bar)
        row = QHBoxLayout(controls)
        row.setContentsMargins(5, 0, 5, 0)
        row.setSpacing(4)
        self.back = QAction("后退", window)
        self.forward = QAction("前进", window)
        for a, key, label, step in [
            (self.back, "Alt+Left", "后退", -1),
            (self.forward, "Alt+Right", "前进", 1),
        ]:
            a.setShortcut(key)
            a.setToolTip(label + "    " + key)
            a.setStatusTip(label + "    " + key)
            a.triggered.connect(lambda checked=False, k=step: self.travel(k))
            window.addAction(a)
            button = Chevron(forward=step > 0)
            button.setDefaultAction(a)
            button.setAccessibleName(label)
            row.addWidget(button)
        bar.setCornerWidget(controls, Qt.Corner.TopLeftCorner)
        self.record()
        studio = window._studio
        studio.pages.currentChanged.connect(self.page_changed)
        studio.documentLoaded.connect(self.open_source)
        studio.editor.textChanged.connect(self.edited)
        window._dynamics.created.connect(self.new_dynamic)
        window._dynamics.changed.connect(self.dynamic_edit)
        window._model_view.modelChanged.connect(self.linear_edit)
        self.history: list[tuple[str, str, str]] = []

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self.picker and event.type() == QEvent.Type.MouseButtonDblClick:
            self.rename()
            return True
        return super().eventFilter(obj, event)

    def error(self, message: str) -> None:
        self.w._status_message(message)
        self.w._studio.log(message, error=True)

    def busy(self, busy: bool) -> None:
        self.w._stack.setEnabled(not busy)
        self.w._project_menu.setEnabled(not busy)
        self.picker.setEnabled(not busy)
        self.buttons()
        if busy:
            self.w._status_message("正在处理工程…")

    def refresh(self) -> None:
        with QSignalBlocker(self.picker):
            self.picker.clear()
            for m in self.book.models:
                self.picker.addItem(m.name, m.key)
            self.picker.setCurrentIndex(self.picker.findData(self.book.active))
        self.sync_title()
        if hasattr(self.w, "review"):
            self.w.review.sync()
        self.nodes.clear()
        self.tree.clear()
        groups = {}
        for m in self.book.models:
            node = QTreeWidgetItem(self.tree, [m.name])
            node.setData(0, Qt.ItemDataRole.UserRole, (m.key, ""))
            groups[m.key] = node
        for key, rid, stamp in self.history:
            if key not in groups:
                groups[key] = QTreeWidgetItem(self.tree, ["其他运行"])
            parent = groups[key]
            node = QTreeWidgetItem(parent, [f"运行 {parent.childCount()+1:02}    {stamp[11:19]}"])
            node.setData(0, Qt.ItemDataRole.UserRole, (key, rid))
            self.nodes[rid] = node
        if self.book.active in groups:
            groups[self.book.active].setExpanded(True)
        self.highlight_run(self.w._results_view.selected_run_id or "")

    def highlight_run(self, rid: str) -> None:
        node = self.nodes.get(rid)
        if node is None:
            return
        parent = node.parent()
        parent.setExpanded(True)
        self.tree.setCurrentItem(node)
        caption = self.w._results_view.preview_caption
        caption.setTextFormat(Qt.TextFormat.PlainText)
        caption.setText(f"只读预览   ·   {parent.text(0)}   /   {node.text(0)}")
        caption.setToolTip(caption.text())
        caption.show()

    def reload_history(self) -> None:
        store = self.w._store
        if isinstance(store, ProjectFile):

            def loaded(items: list[tuple[str, str, str]]) -> None:
                if self.w._store is store:
                    self.history = items
                    self.w._run_count = len(items)
                    self.w._update_chips()
                    self.refresh()
                    if self.w._vm.pane == "compare":
                        self.w.compare.refresh()

            self.tree_job.start(lambda _: store.history(), loaded)

    def tree_click(self, item: QTreeWidgetItem) -> None:
        pair = item.data(0, Qt.ItemDataRole.UserRole)
        if pair and pair[1]:
            self.preview(pair[1])
        elif pair:
            item.setExpanded(not item.isExpanded())

    def tree_rename(self, item: QTreeWidgetItem) -> None:
        if item.parent() is None:
            pair = item.data(0, Qt.ItemDataRole.UserRole)
            if pair:
                self.select(pair[0])

    def preview(self, rid: str) -> None:
        history = self.w._results_view._history
        index = history.findData(rid)
        if index >= 0:
            history.setCurrentIndex(index)
        elif self.w._store:
            self.w._results_view.set_project(self.w._store, rid)

    def mark(self) -> None:
        self.dirty = True
        self.w._project_label.setText(self.w._project_name + "  •")

    def replace_source(self, source: str, pane: str, kind: str = "", *, new: bool = False) -> Draft:
        self.edit_serial += 1
        self.incomplete.discard(pane)
        current = self.book.current
        if new or current is None or (kind and family(current.source) != kind):
            current = self.book.add(source, kind)
            self.undo = None
            self.refresh()
        else:
            current.edit(source)
        self.bound[pane] = (current.key, current.revision)
        self.owners[pane] = current.key
        self.mark()
        return current

    def open_source(self, source: str, name: str = "") -> None:
        if not self.muted:
            model = self.replace_source(source, "studio", new=True)
            if name.strip():
                used = {m.name.casefold() for m in self.book.models if m is not model}
                base = name.strip()[:80]
                label, n = base, 1
                while label.casefold() in used:
                    n += 1
                    suffix = f" ({n})"
                    label = base[: 80 - len(suffix)] + suffix
                self.book.rename(model.key, label)
                self.refresh()
            self.sync_title()
            QTimer.singleShot(0, self.record)

    def sync_title(self) -> None:
        m, studio = self.book.current, self.w._studio
        if m and self.owners.get("studio") == m.key and studio._name != m.name:
            studio._name = m.name
            studio.title.setText(m.name)
            studio.title.setToolTip(m.name)

    def edited(self) -> None:
        studio = self.w._studio
        if not self.muted and not studio.loading and studio.pages.currentWidget() != studio.blank:
            self.replace_source(studio.editor.toPlainText(), "studio")

    def new_dynamic(self) -> None:
        if self.muted:
            return
        model = self.w._dynamics.model
        if model is not None:
            self.replace_source(dynamic_source(model), "dynamics", "dynamic", new=True)
            self.record()

    def dynamic_edit(self) -> None:
        if (
            self.muted
            or self.w._vm.pane != "dynamics"
            or not self.w._dynamics.model
            or not self.w._dynamics.revision.text().startswith("草稿")
        ):
            return
        try:
            model = self.w._dynamics.current_model()
        except (ValueError, OverflowError):
            self.incomplete.add("dynamics")
            self.edit_serial += 1
            self.mark()
            return
        self.replace_source(dynamic_source(model), "dynamics", "dynamic")

    def new_linear(self, request: SolveRequest) -> None:
        self._store_linear(request, new=True)
        self.muted = True
        try:
            self.w._model_view.set_model_request(request)
        finally:
            self.muted = False
        self.record()
        self.w.review.sync()

    def linear_edit(self) -> None:
        if self.muted or self.w._vm.pane != "model" or not self.w._model_view.model_shape[0]:
            return
        request, _ = self.w._model_view.to_request()
        if not request:
            self.incomplete.add("model")
            self.edit_serial += 1
            self.mark()
            return
        self._store_linear(request)

    def _store_linear(self, request: SolveRequest, *, new: bool = False) -> None:
        before = self.revision_key()
        entry = self.replace_source(linear_source(request), "model", "linear", new=new)
        extra: JsonObject = {
            "units": [v.unit for v in request.variables],
            "constraints": [c.id for c in request.constraints],
            "constraint_units": [c.unit for c in request.constraints],
            "objective_unit": request.objective_unit,
        }
        if before == (entry.key, entry.revision) and entry.extra != extra:
            entry.revision += 1
            self.bound["model"] = (entry.key, entry.revision)
        entry.extra = extra

    def revision_key(self) -> tuple[str, int] | None:
        m = self.book.current
        return (m.key, m.revision) if m else None

    def share_response(self, key: tuple[str, int], response: TimeResponse) -> None:
        # Keep large traces bounded. Historical previews never populate this cache.
        self.responses.pop(key, None)
        self.responses[key] = response
        if len(self.responses) > 4:
            del self.responses[next(iter(self.responses))]
        if key != self.revision_key():
            return
        for pane in ("studio", "dynamics"):
            if self.bound.get(pane) == key and pane not in self.incomplete:
                self._show_response(pane, response)

    def _show_response(self, pane: str, response: TimeResponse) -> None:
        if pane == "dynamics":
            self.w._dynamics.display(response)
        elif pane == "studio":
            studio = self.w._studio
            if studio.active is None:
                studio.active = parse_script(studio.editor.toPlainText())
            studio.display(response)

    def apply_page(self, pane: str) -> None:
        if self.muted or pane not in ("model", "studio", "dynamics"):
            return
        m = self.book.current
        required = {"dynamics": "dynamic", "model": "linear"}.get(pane)
        if required and (not m or family(m.source) != required):
            key = self.owners.get(pane)
            m = next(
                (
                    x
                    for x in reversed(self.book.models)
                    if x.key == key and family(x.source) == required
                ),
                None,
            )
            if m:
                self.book.active = m.key
                self.refresh()
            else:
                return
        if m and pane in self.incomplete and self.owners.get(pane) != m.key:
            self.incomplete.discard(pane)
        if m is None or self.bound.get(pane) == (m.key, m.revision):
            return
        self.muted = True
        try:
            if pane == "studio":
                self.w._studio.load(m.source, m.name)
            else:
                parsed = parse_script(m.source).model
                if pane == "dynamics" and isinstance(parsed, DynamicModel):
                    self.w._dynamics.start_model(parsed, {"source": "project"})
                if pane == "model" and isinstance(parsed, Problem):
                    self.w._model_view.set_model_request(linear_request(parsed, m.extra))
            self.bound[pane] = (m.key, m.revision)
            self.owners[pane] = m.key
            response = self.responses.get((m.key, m.revision))
            if response is not None and pane not in self.incomplete:
                self._show_response(pane, response)
        except (ValueError, TypeError) as exc:
            if pane == "dynamics":
                self.w._dynamics.clear()
            if pane == "model":
                self.w._model_view.clear_model()
            self.error(f"请先补全模型参数。{exc}")
        finally:
            self.muted = False

    def select(self, key: str, edit: bool = True) -> None:
        if not any(m.key == key for m in self.book.models):
            return
        self.book.active = key
        self.picker.setCurrentIndex(self.picker.findData(key))
        if edit:
            self.w._switch_pane("studio")
            studio = self.w._studio
            if studio.pages.currentWidget() == studio.blank:
                studio._page(studio.editor)
            self.record()

    def rename(self) -> None:
        m = self.book.current
        if m:
            name, ok = QInputDialog.getText(self.w, "重命名模型", "模型名称", text=m.name)
            if ok:
                try:
                    self.book.rename(m.key, name)
                except ValueError as exc:
                    self.error(str(exc))
                    return
                self.refresh()
                self.mark()

    def duplicate(self) -> None:
        m = self.book.current
        if m:
            duplicate = self.book.add(m.source)
            duplicate.dataset, duplicate.version = m.dataset, m.version
            duplicate.mapping = m.mapping.copy()
            duplicate.extra = m.extra.copy()
            self.refresh()
            self.mark()
            self.select(duplicate.key)

    def can_trial(self) -> bool:
        return bool(
            self.book.current
            and not self.incomplete
            and not self.jobs.is_busy
            and not self.w._bridge.is_busy
            and not self.w._studio.jobs.is_busy
        )

    def remember_change(self, before: Draft, current: Draft) -> None:
        self.undo = before, replace(current)
        self.edit_serial += 1

    def apply_trial(self, source: str) -> None:
        m = self.book.current
        if m is None or not self.can_trial():
            return
        before = replace(m)
        m.edit(source)
        self.remember_change(before, m)
        self.mark()
        self.select(m.key)

    def rollback(self) -> None:
        m = self.book.current
        if not self.undo or not m or self.undo[0].key != m.key:
            return
        before, applied = self.undo
        source = undo_source(before.source, applied.source, m.source)
        if (
            source is None
            or self.incomplete
            or any(
                getattr(m, k) != getattr(applied, k)
                for k in ("dataset", "version", "mapping", "extra", "origin")
            )
        ):
            self.error(T.UNDO_CONFLICT)
            return
        m.source = source
        m.revision += 1
        m.dataset, m.version, m.mapping = before.dataset, before.version, before.mapping
        m.extra, m.origin = before.extra, before.origin
        self.undo = None
        self.edit_serial += 1
        self.mark()
        self.select(m.key)

    def restore(self, snap: JsonObject, rid: str) -> bool:
        m = next((m for m in self.book.models if m.key == snap.get("model_id")), None)
        source = snap.get("draft")
        if not m or not isinstance(source, str):
            return False
        if (
            QMessageBox.question(
                self.w,
                "恢复参数",
                f"将「{m.name}」恢复至所选运行的参数和数据版本？可从工程菜单撤销。",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return True
        before = replace(m)
        m.edit(source)
        m.origin = rid
        m.extra = cast(JsonObject, snap.get("extra") or {})
        m.revision += 1
        m.dataset = str(snap.get("dataset") or "")
        m.version = int(str(snap.get("data_version") or 0))
        m.mapping = cast(dict[str, str], snap.get("mapping") or {})
        self.remember_change(before, m)
        self.mark()
        self.select(m.key)
        return True

    def page_changed(self) -> None:
        if not self.visiting and not self.muted and not self.w._studio.loading:
            self.record()

    def record(self) -> None:
        if self.muted or self.visiting:
            return
        pane = self.w._vm.pane
        self.book.pane = pane
        page = self.w._studio.pages.currentIndex() if pane == "studio" else -1
        rid = self.w._results_view.selected_run_id if pane == "run" else ""
        target = (pane, page, self.book.active, rid or "")
        if self.index < 0 or self.stack[self.index] != target:
            self.stack[self.index + 1 :] = [target]
            self.index += 1
        self.buttons()

    def buttons(self) -> None:
        enabled = not self.jobs.is_busy
        self.back.setEnabled(enabled and self.index > 0)
        self.forward.setEnabled(enabled and self.index + 1 < len(self.stack))

    def travel(self, delta: int) -> None:
        if not 0 <= self.index + delta < len(self.stack):
            if self.w._vm.pane == "providers":
                self.w._switch_pane("studio")
            return
        self.index += delta
        pane, page, key, rid = self.stack[self.index]
        self.visiting = True
        try:
            self.book.pane = pane
            if key:
                self.select(key, False)
            else:
                self.book.active = ""
                self.picker.setCurrentIndex(-1)
            self.w._switch_pane(pane)
            studio = self.w._studio
            if pane == "studio":
                widget = studio.pages.widget(page)
                if widget is studio.builder:
                    studio._show_builder()
                elif widget is not None:
                    studio._page(widget)
            if rid:
                self.preview(rid)
        finally:
            self.visiting = False
            self.buttons()

    def keep(self, resume: Callable[[], None] | None = None) -> bool:
        self.w._studio._flush_edit()
        if not self.w.data_view.ready(resume):
            return False
        if self.jobs.is_busy or self.w._bridge.is_busy:
            self.error("请等待当前任务完成，或先取消任务。")
            return False
        if not self.dirty and not self.w.data_view.modified:
            return True
        answer = QMessageBox.question(
            self.w,
            "工程尚未保存",
            T.SAVE_PROJECT_HINT,
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            self.save(resume=resume)
            return False
        return answer == QMessageBox.StandardButton.Discard

    def choose(self, create: bool) -> None:
        if not self.keep(lambda: self.choose(create)):
            return
        picker = QFileDialog.getSaveFileName if create else QFileDialog.getOpenFileName
        name = picker(self.w, "新建工程" if create else "打开工程", "", FILTER)[0]
        if name:
            self.open(Path(name), create)

    def open(self, path: Path, create: bool = False) -> None:
        if create:
            path = path.with_suffix(".mathagent")

        def read(stop: Callable[[], bool]) -> tuple[ProjectFile, Book]:
            pair = (ProjectFile.new(path), Book()) if create else ProjectFile.read(path)
            return pair

        self.jobs.start(read, self.install)

    def install(self, pair: tuple[ProjectFile, Book]) -> None:
        store, book = pair
        self.muted = True
        self.book = book
        self.edit_serial += 1
        self.incomplete.clear()
        self.owners.clear()
        self.bound.clear()
        self.responses.clear()
        self.history = []
        self.undo = None
        self.stack.clear()
        self.index = -1
        self.w._use_project(store, store.directory.stem, len(self.history))
        self.muted = False
        self.refresh()
        self.reload_history()
        self.w._switch_pane(
            book.pane if book.pane in self.w._tabs and book.pane != "providers" else "studio"
        )
        self.clean()

    def clean(self) -> None:
        self.dirty = False
        self.w._project_label.setText(self.w._project_name)
        self.w._status_message("工程已就绪")

    def save_as(self) -> None:
        self.save(True)

    def save(self, copy: bool = False, resume: Callable[[], None] | None = None) -> None:
        if self.jobs.is_busy:
            return
        store = self.w._store
        path: Path | None = None
        if copy or not isinstance(store, ProjectFile):
            name = QFileDialog.getSaveFileName(self.w, "保存为新工程", "", FILTER)[0]
            if not name:
                return
            path = Path(name).with_suffix(".mathagent")
        self.write(path, resume)

    def write(self, path: Path | None, resume: Callable[[], None] | None = None) -> None:
        self.w._studio._flush_edit()
        if not self.w.data_view.prepare_save(lambda: self.write(path, resume)):
            return
        if self.incomplete:
            self.error(T.INVALID_DRAFT)
            return
        store = self.w._store
        book = self.book.freeze()

        def save(stop: Callable[[], bool]) -> tuple[ProjectFile, int]:
            if path:
                target = ProjectFile.save_as(
                    path, book, store if isinstance(store, ProjectFile) else None
                )
            elif isinstance(store, ProjectFile):
                target = store
                target.save_book(book)
            else:
                raise ValueError("请先保存工程")
            return target, len(target.run_ids)

        def done(pair: tuple[ProjectFile, int]) -> None:
            target, count = pair
            if store is not target:
                self.w.review.rebind(target.identity)
                self.w._use_project(target, target.directory.stem, count, clear_editor=False)
            self.clean()
            if resume:
                resume()

        self.jobs.start(save, done)

    def default(self, resume: Callable[[], None]) -> None:
        root = Path(
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        )
        from datetime import datetime

        path = root / "projects" / datetime.now().strftime("实验 %Y%m%d-%H%M%S-%f.mathagent")

        def opened(target: ProjectFile) -> None:
            self.w.review.rebind(target.identity)
            self.w._use_project(target, target.directory.stem, 0, clear_editor=False)
            if self.dirty:
                self.mark()
            resume()

        self.jobs.start(lambda _: ProjectFile.new(path), opened)

    def snapshot(self, raw: JsonObject) -> JsonObject:
        m = self.book.current
        if not m:
            return raw
        if isinstance(self.w._store, ProjectFile):
            raw = {
                k: v
                for k, v in raw.items()
                if k
                not in (
                    "sentence",
                    "prompt",
                    "messages",
                    "thought",
                    "reasoning",
                    "conversation",
                    "question",
                )
            }
        return self.book.run_snapshot(raw)
