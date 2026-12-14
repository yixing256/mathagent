"""关于视图：版本、技术栈与治理包证据（真实内容，无占位按钮）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from mathagent import __version__
from mathagent.app.i18n import workspace as W
from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.widgets import make_card, set_property, status_pill


class AboutView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        card, layout = make_card(f"MathAgent    {__version__}", "数学建模工作台")
        keys = QGridLayout()
        keys.setHorizontalSpacing(22)
        keys.setVerticalSpacing(12)
        for i, (shortcut, description) in enumerate(W.HELP):
            key = QLabel(shortcut)
            key.setObjectName("shortcutKey")
            keys.addWidget(key, i, 0)
            keys.addWidget(QLabel(description), i, 1)
        keys.setColumnStretch(1, 1)
        layout.addLayout(keys)
        root.addWidget(card)
        card, layout = make_card("从一组参数到一份可复核的结果")
        for text in W.GUIDE:
            note = QLabel(text)
            note.setWordWrap(True)
            layout.addWidget(note)
        details = QPushButton(T.ABOUT_HINT)
        details.setObjectName("taskAction")
        details.setCheckable(True)
        layout.addWidget(details, 0, Qt.AlignmentFlag.AlignLeft)
        body = QLabel(T.ABOUT_BODY)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setObjectName("hint")
        body.setWordWrap(True)
        body.hide()
        details.toggled.connect(body.setVisible)
        layout.addWidget(body)
        self._guard = status_pill("治理包自检：待运行")
        self._guard.hide()
        layout.addWidget(self._guard)
        root.addWidget(card)
        root.addStretch(1)

    def set_guard_status(self, text: str, ok: bool) -> None:
        self._guard.show()
        self._guard.setText(text)
        set_property(self._guard, "state", "ok" if ok else "bad")
