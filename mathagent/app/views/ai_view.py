"""AI 解读视图（B4 第一步）：发送前可预览摘要。

首版只生成本地可解释文本，❌ 不发起网络请求、不显示 / 保存密钥
（10-role-ui.md §8、00-base.md §7）。协议接入由 D 角色在后续 PR 完成。
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import make_card, section_title
from mathagent.core.lp_types import Solution


class AiView(QWidget):
    """按选中的一次运行生成结构化摘要，数值与计算结果分栏。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.AI_TITLE, T.AI_HINT)
        layout.addWidget(section_title(T.AI_SUMMARY_TITLE))
        self._summary = QPlainTextEdit()
        self._summary.setReadOnly(True)
        self._summary.setMinimumHeight(200)
        self._summary.setPlainText(T.AI_NO_RESULT)
        layout.addWidget(self._summary)

        copy_row = QWidget()
        copy_layout = QHBoxLayout(copy_row)
        copy_layout.setContentsMargins(0, 0, 0, 0)
        copy = QPushButton(T.AI_COPY)
        copy.clicked.connect(self._copy)
        copy_layout.addWidget(copy)
        copy_layout.addStretch(1)
        layout.addWidget(copy_row)

        note = QLabel(T.AI_DISCLAIMER)
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        self._feedback = QLabel("")
        self._feedback.setObjectName("hint")
        layout.addWidget(self._feedback)
        root.addWidget(card)
        root.addStretch(1)

    def set_solution(self, task_id: str, solution: Solution) -> None:
        lines = [f"运行：{task_id}", f"求解状态：{solution.solve_status}"]
        if solution.solve_status == "optimal":
            lines.append(f"目标值：{solution.objective} {solution.objective_unit}")
            lines.append("变量取值：")
            lines.extend(f"  · {var_id} = {value}" for var_id, value in solution.values.items())
            lines.append("约束余量：")
            lines.extend(
                f"  · {item.entity_id}：余量 {item.slack}，违反量 {item.violation}"
                for item in solution.diagnostics
            )
        else:
            lines.append(T.RUN_NO_OPTIMAL.format(status=solution.solve_status))
            lines.extend(f"  · {issue.message}" for issue in solution.issues)
        self._summary.setPlainText("\n".join(lines))
        self._feedback.setText("")

    def _copy(self) -> None:
        clipboard = QApplication.clipboard()
        clipboard.setText(self._summary.toPlainText())
        self._feedback.setText(T.AI_COPIED)
