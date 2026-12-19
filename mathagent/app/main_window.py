"""主窗口：只做装配（菜单 / 工具栏 / 导航 / 状态栏 / 停靠）。

❌ 窗口类里不写业务计算：求解经 SolveBridge → services → solvers，
文件读取经 FileBridge，全部在工作线程（00-base.md §6、10-role-ui.md §1）。
主题切换只在 token 层；模式切换只控制页签可见性与文案。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSettings, QStandardPaths, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.services_bridge import SolveBridge, WorkbenchJobs
from mathagent.app.viewmodels.workbench_vm import Mode, Theme, WorkbenchViewModel
from mathagent.app.views.about_view import AboutView
from mathagent.app.views.ai_view import AiView
from mathagent.app.views.import_view import ImportView
from mathagent.app.views.mode_gate import ModeGate
from mathagent.app.views.model_view import ModelView
from mathagent.app.views.results_view import ResultsView
from mathagent.core.contracts import JsonObject
from mathagent.services import modeling
from mathagent.services.model_codec import AnySolution
from mathagent.services.modeling import ModelProposal
from mathagent.services.project_store import ProjectExistsError, ProjectStore
from mathagent.services.resources import load_stylesheet, tokens_for
from mathagent.services.solve_feedback import status_label
from mathagent.services.solve_service import SolveRequest

SETTINGS_ORG = "MathAgent"
SETTINGS_APP = "Workbench"


def _project_info(store: ProjectStore) -> tuple[ProjectStore, str, int]:
    manifest = store.manifest
    return store, manifest.name, len(manifest.run_ids)


class MainWindow(QMainWindow):
    """工作台装配根；所有用户可见行为由各 view 与 viewmodel 承担。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        project: ProjectStore | None = None,
        settings: QSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("workbenchRoot")
        self.setWindowTitle(T.WINDOW_TITLE)
        self.resize(1280, 800)
        self._vm = WorkbenchViewModel(self)
        self._bridge = SolveBridge(self)
        self._jobs = WorkbenchJobs(self)
        self._proposal: ModelProposal | None = None
        self._current_run_id = ""
        self._settings = settings if settings is not None else QSettings(SETTINGS_ORG, SETTINGS_APP)
        self._store = project
        self._task_projects: dict[str, ProjectStore] = {}
        self._active_task = ""
        self._closing = False
        self._run_count = 0
        self._tabs: dict[str, QPushButton] = {}
        self._pane_index: dict[str, int] = {}

        self._build()
        self._connect()
        self._model_changed()
        self._apply_theme(self._vm.theme)
        if project is not None:
            self._use_project(*_project_info(project))
        QTimer.singleShot(0, self._restore_and_maybe_gate)

    # ------------------------------------------------------------------ 装配
    def _build(self) -> None:
        menu = self.menuBar().addMenu(T.PROJECT_MENU)
        self._project_menu = menu
        menu.addAction(T.PROJECT_NEW, lambda: self._choose_project(create=True))
        menu.addAction(T.PROJECT_OPEN, lambda: self._choose_project(create=False))
        menu.addAction(T.PROJECT_REUSE, self._restore_selected_model)
        central = QWidget()
        central.setObjectName("workbenchRoot")
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        central_layout.addWidget(self._build_top_bar())

        content = QWidget()
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(18, 18, 24, 24)
        content_layout.setSpacing(18)
        content_layout.addWidget(self._build_side_nav())
        self._stack = self._build_stack()
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._stack)
        content_layout.addWidget(scroll, 1)
        central_layout.addWidget(content, 1)
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())

    def _build_top_bar(self) -> QFrame:
        top = QFrame()
        top.setObjectName("topBar")
        top.setMinimumHeight(70)
        layout = QHBoxLayout(top)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.setSpacing(12)

        brand = QWidget()
        brand_layout = QVBoxLayout(brand)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(2)
        name = QLabel(T.APP_TITLE)
        name.setObjectName("brandLabel")
        subtitle = QLabel(T.APP_SUBTITLE)
        subtitle.setObjectName("brandSubtitle")
        brand_layout.addWidget(name)
        brand_layout.addWidget(subtitle)
        layout.addWidget(brand)

        self._chip_model = self._chip(T.CHIP_MODEL)
        self._chip_status = self._chip(f"{T.CHIP_STATUS} {T.STATUS_IDLE}")
        self._chip_runs = self._chip(f"{T.CHIP_RUNS} 0")
        for chip in (self._chip_model, self._chip_status, self._chip_runs):
            layout.addWidget(chip)
        layout.addStretch(1)

        self._theme_button = QPushButton(T.TOOLBAR_THEME_LIGHT)
        self._theme_button.setObjectName("toolbarButton")
        self._mode_button = QPushButton(T.TOOLBAR_MODE_PUB)
        self._mode_button.setObjectName("toolbarButton")
        self._cancel_button = QPushButton(T.TOOLBAR_CANCEL)
        self._cancel_button.setObjectName("toolbarButton")
        self._cancel_button.setEnabled(False)
        self._run_button = QPushButton(T.TOOLBAR_RUN)
        self._run_button.setObjectName("primaryButton")
        for button in (
            self._theme_button,
            self._mode_button,
            self._cancel_button,
            self._run_button,
        ):
            layout.addWidget(button)
        return top

    @staticmethod
    def _chip(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("chip")
        return label

    def _build_side_nav(self) -> QFrame:
        side = QFrame()
        side.setObjectName("sideNav")
        side.setFixedWidth(212)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(6)
        title = QLabel(T.NAV_TITLE)
        title.setObjectName("navTitle")
        layout.addWidget(title)

        group = QButtonGroup(self)
        group.setExclusive(True)
        self._group = group
        for index, name in enumerate(T.TAB_ORDER):
            button = QPushButton(T.TAB_LABELS[name])
            button.setObjectName("navTab")
            button.setCheckable(True)
            button.setChecked(index == 0)
            group.addButton(button, index)
            button.clicked.connect(lambda _checked=False, pane=name: self._switch_pane(pane))
            layout.addWidget(button)
            self._tabs[name] = button
        layout.addStretch(1)
        return side

    def _build_stack(self) -> QStackedWidget:
        stack = QStackedWidget()
        stack.setObjectName("paneStack")
        self._model_view = ModelView()
        self._import_view: QWidget = ImportView()
        self._results_view = ResultsView()
        self._ai_view = AiView()
        self._about_view = AboutView()
        views: dict[str, QWidget] = {
            "model": self._model_view,
            "import": self._import_view,
            "run": self._results_view,
            "ai": self._ai_view,
            "about": self._about_view,
        }
        for index, name in enumerate(T.TAB_ORDER):
            stack.addWidget(views[name])
            self._pane_index[name] = index
        return stack

    # ------------------------------------------------------------------ 连接
    def _connect(self) -> None:
        self._theme_button.clicked.connect(self._toggle_theme)
        self._mode_button.clicked.connect(self._toggle_mode)
        self._run_button.clicked.connect(self._run)
        self._cancel_button.clicked.connect(self._cancel)
        self._vm.themeChanged.connect(self._on_theme_changed)
        self._vm.modeChanged.connect(self._on_mode_changed)
        self._bridge.busyChanged.connect(self._on_busy)
        self._bridge.resultReady.connect(self._on_result)
        self._bridge.failed.connect(self._on_failed)
        self._bridge.settled.connect(self._on_settled)
        assert isinstance(self._import_view, ImportView)
        self._import_view.modelReady.connect(self._imported)
        self._model_view.sentenceSubmitted.connect(self._build_sentence)
        self._model_view.modelChanged.connect(self._model_changed)
        self._jobs.busyChanged.connect(self._on_busy)
        self._jobs.failed.connect(self._model_failed)
        self._results_view.runSelected.connect(self._selected)
        self._ai_view.stopped.connect(self._finish_close)
        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        shortcut.activated.connect(self._run)

    # ------------------------------------------------------------------ 主题 / 模式
    def _toggle_theme(self) -> None:
        self._vm.set_theme("dark" if self._vm.theme == "light" else "light")

    def _toggle_mode(self) -> None:
        self._vm.set_mode("pub" if self._vm.mode == "pro" else "pro")

    def _on_theme_changed(self, theme: str) -> None:
        resolved: Theme = "dark" if theme == "dark" else "light"
        self._apply_theme(resolved)
        self._settings.setValue("theme", resolved)

    def _apply_theme(self, theme: Theme) -> None:
        self.setStyleSheet(load_stylesheet(theme))
        tokens = tokens_for(theme)
        self._results_view._fit_chart.set_theme(theme)
        self._results_view.chart.set_theme_colors(
            tokens["brand"],
            tokens["violet"],
            tokens["ink"],
            tokens["muted"],
            tokens["grid"],
        )
        self._theme_button.setText(
            T.TOOLBAR_THEME_DARK if theme == "dark" else T.TOOLBAR_THEME_LIGHT
        )

    def _on_mode_changed(self, mode: str) -> None:
        resolved: Mode = "pub" if mode == "pub" else "pro"
        labels = T.TAB_PUB_LABELS if resolved == "pub" else T.TAB_LABELS
        for name, button in self._tabs.items():
            button.setText(labels[name])
            button.setVisible(not (resolved == "pub" and name in T.ADVANCED_TABS))
        if resolved == "pub" and self._vm.pane in T.ADVANCED_TABS:
            self._switch_pane("model")
        self._mode_button.setText(T.TOOLBAR_MODE_PRO if resolved == "pub" else T.TOOLBAR_MODE_PUB)
        self._settings.setValue("mode", resolved)

    def _switch_pane(self, name: str) -> None:
        self._stack.setCurrentIndex(self._pane_index[name])
        self._vm.set_pane(name)
        button = self._tabs[name]
        if not button.isChecked():
            button.setChecked(True)

    # ------------------------------------------------------------------ 运行
    def _run(self) -> None:
        if self._bridge.is_busy or self._jobs.is_busy:
            return
        request, error = self._model_view.to_request()
        if request is None:
            self._results_view.show_error(error)
            self.statusBar().showMessage(error, 5000)
            return
        proposal = self._proposal
        if proposal is None or proposal.request != request or not self._model_view.revision_id:
            proposal = ModelProposal(
                request=request,
                snapshot={
                    "revision_id": f"rev-{uuid4().hex}",
                    "parent_revision_id": self._model_view.revision_id or None,
                    "source": "form",
                },
            )
        self._solve_proposal(proposal)

    def _build_sentence(self, sentence: str) -> None:
        if self._jobs.is_busy or self._bridge.is_busy:
            return
        self._model_view.set_modeling_message(T.MODELING_BUSY)
        self._vm.set_status("running", T.MODELING_BUSY)
        self._update_chips()
        self._jobs.start(
            lambda stop: modeling.propose_model(sentence, should_stop=stop),
            self._accept_proposal,
        )

    def _accept_proposal(self, proposal: ModelProposal) -> None:
        parent = self._model_view.revision_id
        if parent:
            proposal = ModelProposal(
                proposal.request, {**proposal.snapshot, "parent_revision_id": parent}
            )
        self._model_view.set_model_request(proposal.request, str(proposal.snapshot["revision_id"]))
        self._solve_proposal(proposal)

    def _open_default(self, resume: Callable[[], None]) -> None:
        root = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        directory = Path(root) / "projects" / T.PROJECT_DEFAULT

        def open_default(_stop: Callable[[], bool]) -> tuple[ProjectStore, str, int]:
            try:
                store = ProjectStore.create(directory, T.PROJECT_DEFAULT)
            except ProjectExistsError:
                store = ProjectStore.open(directory)
            return _project_info(store)

        def opened(info: tuple[ProjectStore, str, int]) -> None:
            self._use_project(*info, clear_editor=False)
            resume()

        self._jobs.start(open_default, opened)

    def _snapshot(self, raw: JsonObject) -> JsonObject:
        return raw

    def _solve_proposal(self, proposal: ModelProposal) -> None:
        if self._store is None:
            self._open_default(lambda: self._solve_proposal(proposal))
            return
        try:
            self._current_run_id = f"run-{uuid4().hex}"
            self._active_task = self._bridge.submit(
                proposal.request,
                store=self._store,
                run_id=self._current_run_id,
                input_snapshot=self._snapshot(proposal.snapshot),
            )
            self._task_projects[self._active_task] = self._store
            self._proposal = proposal
            self._model_view.set_revision_id(str(proposal.snapshot["revision_id"]))
        except (OSError, ValueError, RuntimeError) as exc:
            self._on_failed("", str(exc))
            return
        self._results_view.show_busy()
        self._model_view.set_modeling_message(T.RUN_BUSY)
        self._vm.set_status("running", T.STATUS_RUNNING)
        self._update_chips()

    def _cancel(self) -> None:
        if not self._jobs.cancel() and not self._bridge.cancel():
            return
        self._model_view.set_modeling_message(T.MODELING_CANCELED)
        self._vm.set_status("cancel", T.STATUS_CANCEL)
        self._update_chips()
        self._status_message(T.STATUS_CANCEL)

    def _on_busy(self, busy: bool) -> None:
        busy = self._jobs.is_busy or self._bridge.is_busy
        self._model_view.set_modeling_busy(busy)
        self._run_button.setEnabled(not busy and self._model_view.model_shape[0] > 0)
        self._run_button.setVisible(self._model_view.model_shape[0] > 0)
        self._cancel_button.setEnabled(busy)
        self._cancel_button.setVisible(busy)
        self._import_view.setEnabled(not busy)
        self._project_menu.setEnabled(not busy)

    def _on_result(self, task_id: str, solution: AnySolution) -> None:
        if self._task_projects.get(task_id) is not self._store:
            return
        self._results_view.set_solution(self._current_run_id, solution)
        if self._vm.pane == "model":
            self._switch_pane("run")
        message = (
            T.RUN_OK
            if solution.solve_status in {"optimal", "local_converged", "fitted"}
            else status_label(solution.solve_status)
        )
        self._model_view.set_modeling_message(message)
        self._vm.set_status("done", message)
        self._update_chips()
        self._status_message(f"{message} · {self._current_run_id}")

    def _model_failed(self, message: str) -> None:
        self._model_view.set_modeling_message(message)
        self._vm.set_status("error", T.STATUS_ERROR)
        self._update_chips()
        if self._vm.pane != "model":
            self._status_message(message)

    def _on_failed(self, task_id: str, message: str) -> None:
        self._results_view.show_error(message)
        self._model_failed(message)

    def _update_chips(self) -> None:
        self._chip_status.setText(f"{T.CHIP_STATUS} {self._vm.message or T.STATUS_IDLE}")
        self._chip_runs.setText(f"{T.CHIP_RUNS} {self._run_count}")

    def _status_message(self, text: str) -> None:
        bar = self.statusBar()
        if bar is not None:
            bar.showMessage(text, 5000)

    # ------------------------------------------------------------------ 启动
    def _restore_and_maybe_gate(self) -> None:
        last_project = str(self._settings.value("project/path", ""))
        if self._store is None and last_project:
            self._load_project(last_project, create=False)
        saved_theme = str(self._settings.value("theme", "light"))
        saved_mode = str(self._settings.value("mode", "pro"))
        if saved_theme == "dark":
            self._vm.set_theme("dark")
        if saved_mode == "pub":
            self._vm.set_mode("pub")
        skip = self._settings.value("gate/skip", False, type=bool)
        if skip:
            # 记住选择时直接返回；浮层从未显示，避免「刷新后被浮层永久遮挡」
            return
        gate = ModeGate(self)
        if gate.exec() == QDialog.DialogCode.Accepted and gate.mode is not None:
            resolved: Mode = "pub" if gate.mode == "pub" else "pro"
            self._vm.set_mode(resolved)
            if gate.remember:
                self._settings.setValue("gate/skip", True)

    def _model_changed(self) -> None:
        n, m = self._model_view.model_shape
        self._chip_model.setText(f"{T.CHIP_MODEL} {n} 变·{m} 束")
        self._on_busy(False)

    def _imported(self, model: object) -> None:
        if self._bridge.is_busy or self._jobs.is_busy:
            return
        self._jobs.start(lambda _: modeling.restore_request(model), self._display_request)

    def _display_request(self, request: SolveRequest) -> None:
        self._proposal = None
        self._model_view.set_model_request(request)
        self._switch_pane("model")

    def _choose_project(self, *, create: bool) -> None:
        if self._bridge.is_busy:
            return
        path = QFileDialog.getExistingDirectory(self, T.PROJECT_NEW if create else T.PROJECT_OPEN)
        if not path:
            return
        self._load_project(path, create=create)

    _empty_project_pane = "model"

    def _load_project(self, path: str, *, create: bool) -> None:
        def load(_stop: Callable[[], bool]) -> tuple[ProjectStore, str, int]:
            store = (
                ProjectStore.create(path, Path(path).name) if create else ProjectStore.open(path)
            )
            return _project_info(store)

        def opened(info: tuple[ProjectStore, str, int]) -> None:
            self._use_project(*info)
            self._switch_pane("run" if self._run_count else self._empty_project_pane)

        self._model_view.set_modeling_message(T.PROJECT_LOADING)
        self._jobs.start(load, opened)

    def _use_project(
        self, store: ProjectStore, name: str, run_count: int, *, clear_editor: bool = True
    ) -> None:
        if clear_editor:
            self._proposal = None
            self._model_view.clear_model()
            self._model_changed()
            self._vm.set_status("idle")
        self._store = store
        self._active_task = ""
        self._run_count = run_count
        self._settings.setValue("project/path", str(store.directory))
        self._project_menu.setTitle(f"{T.PROJECT_MENU} · {name}")
        self._ai_view.select_run(store, None)
        self._results_view.set_project(store)
        self._update_chips()

    def _selected(self, run_id: str) -> None:
        record = self._results_view.selected_record if run_id else None
        self._ai_view.select_run(
            self._store, record, self._results_view.selected_summary if record else ""
        )

    def _restore_selected_model(self) -> None:
        record = self._results_view.selected_record
        if record is None:
            return
        self._switch_pane("model")
        self._model_view.set_modeling_message(T.RESTORE_BUSY)
        snapshot = dict(record.input_snapshot or {})
        if not isinstance(snapshot.get("revision_id"), str) or not snapshot["revision_id"]:
            snapshot["revision_id"] = record.run_id
        snapshot.setdefault("source", "history")

        def restored(request: SolveRequest) -> None:
            self._proposal = ModelProposal(request=request, snapshot=snapshot)
            self._model_view.set_model_request(
                request, str(snapshot.get("revision_id", record.run_id))
            )

        self._jobs.start(lambda _: modeling.restore_request(record.problem), restored)

    def _on_settled(self, task_id: str, run_id: str, state: str, error: str) -> None:
        store = self._task_projects.pop(task_id, None)
        if store is None or store is not self._store or not run_id:
            return
        self._run_count += 1
        self._update_chips()
        if task_id == self._active_task:
            self._results_view.set_project(store, run_id)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        self._jobs.cancel()
        if self._ai_view.stop():
            event.ignore()
            return
        self._bridge.shutdown()
        super().closeEvent(event)

    def _finish_close(self) -> None:
        if self._closing:
            self.close()

    def set_guard_status(self, text: str, ok: bool) -> None:
        """由入口注入治理包自检结果，显示在「关于」页。"""
        self._about_view.set_guard_status(text, ok)
