"""关于视图：版本、技术栈与治理包证据（真实内容，无占位按钮）。"""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import make_card, set_property, status_pill


class AboutView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        card, layout = make_card(T.ABOUT_TITLE, T.ABOUT_HINT)
        body = QLabel(T.ABOUT_BODY)
        body.setObjectName("hint")
        body.setWordWrap(True)
        layout.addWidget(body)
        self._guard = status_pill("治理包自检：待运行")
        layout.addWidget(self._guard)
        root.addWidget(card)
        root.addStretch(1)

    def set_guard_status(self, text: str, ok: bool) -> None:
        self._guard.setText(text)
        set_property(self._guard, "state", "ok" if ok else "bad")
