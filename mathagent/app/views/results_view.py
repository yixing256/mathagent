"""运行与结果视图（B2 / B3）：等待 / 成功 / 失败三态齐全。

数值只从只读 Solution 读取；无有效解时隐藏最优值、禁用导出
（《计算内核开放接口与联调手册》§读取结果与失败）。
导出 CSV / PNG 引用同一次 task_id，避免串跑。
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TypeVar, cast

from PySide6.QtCore import QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import (
    kpi_card,
    make_card,
    section_title,
    set_property,
    status_pill,
)
from mathagent.core.contracts import ProjectManifest, RunRecord
from mathagent.core.dynamic_types import TimeResponse
from mathagent.core.fit_types import CurveFitProblem, FitPlot, FitSolution
from mathagent.core.lp_types import Diagnostic, Solution
from mathagent.services.explain_result import summary_line
from mathagent.services.export import export_run_csv, export_run_json, export_target
from mathagent.services.model_codec import AnySolution, decode_model, decode_solution
from mathagent.services.model_script import fit_plot
from mathagent.services.project_store import ProjectStore
from mathagent.services.solution_view import run_from_solution
from mathagent.viz.fit_chart import FitChart
from mathagent.viz.result_plot import BarChart, BarSeries, save_png, value_series
from mathagent.viz.time_response import TimeResponseChart

_Result = TypeVar("_Result")

DIAG_HEADERS: tuple[str, ...] = (
    "实体",
    "类型",
    "实际",
    "上限/目标",
    "余量",
    "残差",
    "违反量",
    "单位",
)


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.6g}"


class ResultsView(QWidget):
    """结果页；所有状态由 main_window 经 SolveBridge 信号驱动。"""

    runSelected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._solution: AnySolution | None = None
        self._store: ProjectStore | None = None
        self._record: RunRecord | None = None
        self._summary = ""
        self._revision = 0
        self._io = ThreadPoolExecutor(max_workers=1, thread_name_prefix="result-history")
        self.destroyed.connect(self._io.shutdown)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.RUN_TITLE, T.RUN_HINT)

        self._history = QComboBox()
        self._history.setPlaceholderText("选择历史运行")
        self._history.setAccessibleName("历史运行")
        self._history.currentTextChanged.connect(self._select_run)
        layout.addWidget(self._history)
        self._pill = status_pill(T.STATUS_IDLE)
        layout.addWidget(self._pill)

        kpi_row = QWidget()
        kpi_layout = QHBoxLayout(kpi_row)
        kpi_layout.setContentsMargins(0, 0, 0, 0)
        kpi_layout.setSpacing(10)
        self._kpi_objective = kpi_card("—", T.RUN_KPI_OBJECTIVE)
        self._kpi_status = kpi_card("—", T.RUN_KPI_STATUS)
        self._kpi_iter = kpi_card("—", T.RUN_KPI_ITER)
        self._kpi_violation = kpi_card("—", T.RUN_KPI_VIOLATION)
        for card_widget in (
            self._kpi_objective,
            self._kpi_status,
            self._kpi_iter,
            self._kpi_violation,
        ):
            kpi_layout.addWidget(card_widget)
        layout.addWidget(kpi_row)

        self._chart = BarChart()
        layout.addWidget(self._chart)
        self._response_chart = TimeResponseChart()
        layout.addWidget(self._response_chart)
        self._response_chart.hide()
        self._fit_chart = FitChart()
        self._fit_chart.hide()
        layout.addWidget(self._fit_chart)

        self._diag_title = section_title(T.RUN_DIAGNOSTICS)
        layout.addWidget(self._diag_title)
        self._diag = QTableWidget()
        self._diag.setColumnCount(len(DIAG_HEADERS))
        self._diag.setHorizontalHeaderLabels(list(DIAG_HEADERS))
        self._diag.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._diag.verticalHeader().setVisible(False)
        self._diag.setMinimumHeight(110)
        layout.addWidget(self._diag)

        export_row = QWidget()
        export_layout = QHBoxLayout(export_row)
        export_layout.setContentsMargins(0, 0, 0, 0)
        export_layout.setSpacing(8)
        self._export_csv = QPushButton(T.RUN_EXPORT_CSV)
        self._export_png = QPushButton(T.RUN_EXPORT_PNG)
        self._export_json = QPushButton("导出 JSON")
        self._export_csv.clicked.connect(self.export_csv)
        self._export_png.clicked.connect(self.export_png)
        self._export_json.clicked.connect(self.export_json)
        self._export_csv.setEnabled(False)
        self._export_png.setEnabled(False)
        self._export_json.setEnabled(False)
        export_layout.addWidget(self._export_csv)
        export_layout.addWidget(self._export_png)
        export_layout.addWidget(self._export_json)
        export_layout.addStretch(1)
        layout.addWidget(export_row)

        self._message = QLabel(T.RUN_IDLE)
        self._message.setObjectName("hint")
        self._message.setWordWrap(True)
        layout.addWidget(self._message)
        root.addWidget(card)
        root.addStretch(1)

    @staticmethod
    def _set_kpi(card: QFrame, value: str) -> None:
        label = cast(QLabel | None, card.findChild(QLabel, "kpiValue"))
        if label is not None:
            label.setText(value)

    @staticmethod
    def _set_pill(pill: QLabel, text: str, state: str) -> None:
        pill.setText(text)
        set_property(pill, "state", state)

    @property
    def chart(self) -> BarChart:
        return self._chart

    @property
    def selected_record(self) -> RunRecord | None:
        return self._record

    @property
    def selected_summary(self) -> str:
        return self._summary

    @property
    def selected_run_id(self) -> str | None:
        return self._record.run_id if self._record is not None else None

    def _background(self, work: Callable[[], _Result], done: Callable[[_Result], None]) -> None:
        revision = self._revision
        future = self._io.submit(work)
        timer = QTimer(self)
        timer.setInterval(20)

        def collect() -> None:
            if not future.done():
                return
            timer.stop()
            timer.deleteLater()
            if revision != self._revision:
                return
            try:
                result = future.result()
            except Exception as error:
                self._message.setText(str(error))
                set_property(self._message, "state", "bad")
                return
            done(result)

        timer.timeout.connect(collect)
        timer.start()

    def set_project(self, store: ProjectStore | None, selected_run_id: str | None = None) -> None:
        self._store = store
        with QSignalBlocker(self._history):
            self._history.clear()
        self.show_idle()
        if store is None:
            return

        def populated(manifest: ProjectManifest) -> None:
            run_id = selected_run_id or manifest.current_run_id
            if run_id not in manifest.run_ids:
                run_id = manifest.run_ids[-1] if manifest.run_ids else None
            with QSignalBlocker(self._history):
                self._history.addItems(list(reversed(manifest.run_ids)))
                self._history.setCurrentIndex(self._history.findText(run_id) if run_id else -1)
            if run_id:
                self._select_run(run_id)

        self._background(lambda: store.manifest, populated)

    def _select_run(self, run_id: str) -> None:
        self.show_idle()
        store = self._store
        if not run_id or store is None:
            return

        def load() -> tuple[RunRecord, AnySolution | None, str, FitPlot | None]:
            record = store.load_run(run_id)
            solution = decode_solution(record.solution) if record.solution is not None else None
            problem = decode_model(record.problem)
            view = run_from_solution(
                problem,
                solution if solution is not None else {"solve_status": record.status},
                run_id,
            )
            plot = None
            if (
                isinstance(problem, CurveFitProblem)
                and problem.model == "custom"
                and isinstance(solution, FitSolution)
                and solution.solve_status == "fitted"
            ):
                try:
                    plot = fit_plot(problem, solution.parameters)
                except (ValueError, ArithmeticError):
                    # A formula can be defined at every observation but not between them.
                    plot = None
            return record, solution, summary_line(view), plot

        def display(data: tuple[RunRecord, AnySolution | None, str, FitPlot | None]) -> None:
            record, solution, self._summary, plot = data
            self._record = record
            if solution is None:
                self._message.setText(record.error or record.status)
                self._set_pill(self._pill, record.status, "warn")
                self._set_kpi(self._kpi_status, record.status)
            else:
                self.set_solution(run_id, solution)
                if plot:
                    self._chart.hide()
                    self._fit_chart.show()
                    self._fit_chart.display(plot)
            self._export_csv.setEnabled(True)
            self._export_json.setEnabled(True)
            self.runSelected.emit(run_id)

        self._background(load, display)

    def _clear_result(self) -> None:
        self._revision += 1
        self._solution = None
        self._record = None
        self._summary = ""
        self._diag.setRowCount(0)
        self._chart.set_series(BarSeries((), ()))
        self._set_response_layout(False)
        for card in (self._kpi_objective, self._kpi_status, self._kpi_iter, self._kpi_violation):
            self._set_kpi(card, "—")
        for button in (self._export_csv, self._export_json, self._export_png):
            button.setEnabled(False)
        self.runSelected.emit("")

    def show_idle(self) -> None:
        self._clear_result()
        self._message.setText(T.RUN_IDLE)
        set_property(self._message, "state", "")
        self._set_pill(self._pill, T.STATUS_IDLE, "")

    def show_busy(self) -> None:
        self._clear_result()
        with QSignalBlocker(self._history):
            self._history.setCurrentIndex(-1)
        self._message.setText(T.RUN_BUSY)
        set_property(self._message, "state", "warn")
        self._set_pill(self._pill, T.STATUS_RUNNING, "warn")

    def show_error(self, reason: str) -> None:
        self._clear_result()
        with QSignalBlocker(self._history):
            self._history.setCurrentIndex(-1)
        self._message.setText(T.RUN_FAILED.format(reason=reason))
        set_property(self._message, "state", "bad")
        self._set_pill(self._pill, T.STATUS_ERROR, "bad")

    def set_solution(self, run_id: str, solution: AnySolution) -> None:
        self._solution = solution
        self._set_response_layout(isinstance(solution, TimeResponse))
        if isinstance(solution, TimeResponse):
            self._response_chart.set_response(solution)
            self._set_kpi(self._kpi_objective, _fmt(solution.target))
            self._set_kpi(self._kpi_status, _fmt(solution.output[-1]))
            self._set_kpi(self._kpi_iter, _fmt(solution.scores.get("overshoot")))
            self._set_kpi(self._kpi_violation, _fmt(solution.scores.get("settling_time")))
            self._export_png.setEnabled(True)
            self._set_pill(self._pill, "仿真完成", "ok")
            self._message.setText(f"时域轨迹 · {len(solution.time)} 个采样点 · {run_id}")
            set_property(self._message, "state", "ok")
            return
        valid = solution.solve_status in ("optimal", "fitted", "local_converged")
        if isinstance(solution, FitSolution):
            objective = solution.rss
            values = solution.parameters
            diagnostics: tuple[Diagnostic, ...] = ()
            caption = cast(QLabel | None, self._kpi_objective.findChild(QLabel, "kpiLabel"))
            if caption is not None:
                caption.setText("残差平方和")
            self._diag_title.hide()
            self._diag.hide()
        else:
            objective = solution.objective
            values = solution.values
            diagnostics = solution.diagnostics
        self._set_kpi(self._kpi_objective, _fmt(objective) if valid else "—")
        self._set_kpi(self._kpi_status, str(solution.solve_status))
        self._set_kpi(self._kpi_iter, _fmt(solution.metrics.iterations))
        violation = solution.max_violation if isinstance(solution, Solution) else None
        self._set_kpi(self._kpi_violation, _fmt(violation))
        self._chart.set_series(value_series(values) if valid else BarSeries((), ()))
        self._render_diagnostics(diagnostics)
        self._export_png.setEnabled(bool(valid and values))
        if valid:
            self._message.setText(f"{T.RUN_OK} · {run_id}")
            set_property(self._message, "state", "ok")
            self._set_pill(self._pill, T.STATUS_DONE, "ok")
        else:
            text = T.RUN_NO_OPTIMAL.format(status=solution.solve_status)
            self._message.setText(" · ".join([text, *(issue.message for issue in solution.issues)]))
            set_property(self._message, "state", "warn")
            self._set_pill(self._pill, str(solution.solve_status), "warn")

    def _set_response_layout(self, dynamic: bool) -> None:
        self._fit_chart.hide()
        self._chart.setVisible(not dynamic)
        self._response_chart.setVisible(dynamic)
        self._diag_title.setVisible(not dynamic)
        self._diag.setVisible(not dynamic)
        cards = (self._kpi_objective, self._kpi_status, self._kpi_iter, self._kpi_violation)
        captions = (
            ("目标", "输出终值", "超调量", "调节时间 / s")
            if dynamic
            else (T.RUN_KPI_OBJECTIVE, T.RUN_KPI_STATUS, T.RUN_KPI_ITER, T.RUN_KPI_VIOLATION)
        )
        for card, caption in zip(cards, captions, strict=True):
            label = cast(QLabel, card.findChild(QLabel, "kpiLabel"))
            label.setText(caption)

    def _render_diagnostics(self, diagnostics: tuple[Diagnostic, ...]) -> None:
        self._diag.setRowCount(len(diagnostics))
        for row, diagnostic in enumerate(diagnostics):
            values = (
                diagnostic.entity_id,
                diagnostic.kind,
                _fmt(diagnostic.actual),
                _fmt(diagnostic.limit),
                _fmt(diagnostic.slack),
                _fmt(diagnostic.residual),
                _fmt(diagnostic.violation),
                diagnostic.unit,
            )
            for col, value in enumerate(values):
                self._diag.setItem(row, col, QTableWidgetItem(value))

    def export_csv(self) -> None:
        self._export("csv")

    def export_json(self) -> None:
        self._export("json")

    def export_png(self) -> None:
        self._export("png")

    def _export(self, extension: str) -> None:
        run_id = self.selected_run_id
        store = self._store
        if not run_id or store is None:
            return
        # A native save dialog has its own event loop. Keep the selected run
        # and chart together even if a new calculation finishes in the dialog.
        chart: QWidget = (
            self._response_chart if isinstance(self._solution, TimeResponse) else self._chart
        )
        if not self._fit_chart.isHidden():
            chart = self._fit_chart
            self._fit_chart.motion.setCurrentTime(self._fit_chart.motion.duration())
        image = chart.grab().toImage() if extension == "png" else None
        path, _ = QFileDialog.getSaveFileName(
            self,
            f"导出 {extension.upper()}",
            f"{run_id}.{extension}",
            f"{extension.upper()} (*.{extension})",
        )
        if not path:
            return

        def write() -> Path:
            if image is not None:
                target = export_target(store, path)
                save_png(image, target)
                return target
            if extension == "csv":
                return export_run_csv(store, run_id, path)
            return export_run_json(store, run_id, path)

        self._background(
            write, lambda target: self._message.setText(T.RUN_EXPORTED.format(path=target))
        )
