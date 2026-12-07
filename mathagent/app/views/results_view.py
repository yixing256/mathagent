"""运行与结果视图（B2 / B3）：等待 / 成功 / 失败三态齐全。

数值只从只读 Solution 读取；无有效解时隐藏最优值、禁用导出
（《计算内核开放接口与联调手册》§读取结果与失败）。
导出 CSV / PNG 引用同一次 task_id，避免串跑。
"""

from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtWidgets import (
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
from mathagent.app.views.widgets import kpi_card, make_card, section_title, set_property, status_pill
from mathagent.core.lp_types import Solution
from mathagent.viz.result_plot import BarChart, BarSeries, bar_series, export_png

DIAG_HEADERS: tuple[str, ...] = ("实体", "类型", "实际", "上限/目标", "余量", "残差", "违反量", "单位")


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.6g}"


class ResultsView(QWidget):
    """结果页；所有状态由 main_window 经 SolveBridge 信号驱动。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._solution: Solution | None = None
        self._task_id = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.RUN_TITLE, T.RUN_HINT)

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

        layout.addWidget(section_title(T.RUN_DIAGNOSTICS))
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
        self._export_csv.clicked.connect(self.export_csv)
        self._export_png.clicked.connect(self.export_png)
        self._export_csv.setEnabled(False)
        self._export_png.setEnabled(False)
        export_layout.addWidget(self._export_csv)
        export_layout.addWidget(self._export_png)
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
        label = card.findChild(QLabel, "kpiValue")
        if label is not None:
            label.setText(value)

    @staticmethod
    def _set_pill(pill: QLabel, text: str, state: str) -> None:
        pill.setText(text)
        set_property(pill, "state", state)

    @property
    def chart(self) -> BarChart:
        return self._chart

    def show_idle(self) -> None:
        self._message.setText(T.RUN_IDLE)
        set_property(self._message, "state", "")
        self._set_pill(self._pill, T.STATUS_IDLE, "")

    def show_busy(self) -> None:
        self._message.setText(T.RUN_BUSY)
        set_property(self._message, "state", "warn")
        self._set_pill(self._pill, T.STATUS_RUNNING, "warn")

    def show_error(self, reason: str) -> None:
        self._message.setText(T.RUN_FAILED.format(reason=reason))
        set_property(self._message, "state", "bad")
        self._set_pill(self._pill, T.STATUS_ERROR, "bad")
        self._export_csv.setEnabled(False)
        self._export_png.setEnabled(False)

    def set_solution(self, task_id: str, solution: Solution) -> None:
        self._task_id = task_id
        self._solution = solution
        optimal = solution.solve_status == "optimal"
        self._set_kpi(self._kpi_objective, _fmt(solution.objective) if optimal else "—")
        self._set_kpi(self._kpi_status, str(solution.solve_status))
        self._set_kpi(self._kpi_iter, str(solution.metrics.iterations or 0))
        self._set_kpi(self._kpi_violation, _fmt(solution.max_violation))
        self._chart.set_series(bar_series(solution) if optimal else BarSeries((), ()))
        self._render_diagnostics(solution)
        self._export_csv.setEnabled(optimal)
        self._export_png.setEnabled(optimal)

        if optimal:
            self._message.setText(f"{T.RUN_OK} · {task_id}")
            set_property(self._message, "state", "ok")
            self._set_pill(self._pill, T.STATUS_DONE, "ok")
        else:
            self._message.setText(T.RUN_NO_OPTIMAL.format(status=solution.solve_status))
            set_property(self._message, "state", "warn")
            self._set_pill(self._pill, str(solution.solve_status), "warn")
            for issue in solution.issues:
                self._message.setText(self._message.text() + f" · {issue.message}")

    def _render_diagnostics(self, solution: Solution) -> None:
        self._diag.setRowCount(len(solution.diagnostics))
        for row, diagnostic in enumerate(solution.diagnostics):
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
        if self._solution is None or self._solution.solve_status != "optimal":
            return
        path, _ = QFileDialog.getSaveFileName(
            self, T.RUN_EXPORT_CSV, f"{self._task_id}-report.csv", "CSV 文件 (*.csv)"
        )
        if not path:
            return
        with Path(path).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(("run_id", "字段", "值", "单位"))
            writer.writerow((self._task_id, "目标值", _fmt(self._solution.objective), self._solution.objective_unit))
            for var_id, value in self._solution.values.items():
                writer.writerow((self._task_id, f"变量_{var_id}", _fmt(value), ""))
            for diagnostic in self._solution.diagnostics:
                writer.writerow((self._task_id, f"余量_{diagnostic.entity_id}", _fmt(diagnostic.slack), diagnostic.unit))
        self._message.setText(T.RUN_EXPORTED.format(path=path))

    def export_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, T.RUN_EXPORT_PNG, f"{self._task_id}-result.png", "PNG 图片 (*.png)"
        )
        if path and export_png(self._chart, Path(path)):
            self._message.setText(T.RUN_EXPORTED.format(path=path))
