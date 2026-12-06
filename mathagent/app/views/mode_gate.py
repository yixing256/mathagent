"""启动模式选择浮层（专业版 / 大众版）。

交互依据 20-sop-ui-change.md §2 与上一轮 Web 版修复经验：
- 卡片可键盘聚焦，Enter / Space 选中，Escape 关闭且不误选；
- 「记住选择」由调用方持久化；浮层默认不显示，显示与否由调用方判定，
  避免「记住后刷新浮层永久遮挡」。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mathagent.app.i18n import zh_CN as T


class ModeCard(QFrame):
    """可点击、可键盘操作的模式卡片。"""

    clicked = Signal(str)

    def __init__(self, mode: str, icon: str, name: str, desc: str, feat: str) -> None:
        super().__init__()
        self._mode = mode
        self.setObjectName("gateCard")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(name)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(8)

        ico = QLabel(icon)
        ico.setObjectName("gateIco")
        title = QLabel(name)
        title.setObjectName("gateName")
        description = QLabel(desc)
        description.setObjectName("gateDesc")
        description.setWordWrap(True)
        feature = QLabel(feat)
        feature.setObjectName("gateFeat")
        feature.setWordWrap(True)
        for widget in (ico, title, description, feature):
            layout.addWidget(widget)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.clicked.emit(self._mode)
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self._mode)
            event.accept()
            return
        super().keyPressEvent(event)


class ModeGate(QDialog):
    """返回 (mode, remember)；Escape / 跳过返回 (None, False)。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("modeGate")
        self.setWindowTitle(T.GATE_TITLE)
        self.setModal(True)
        self.setMinimumWidth(660)
        self._mode: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 26, 30, 20)
        root.setSpacing(14)

        title = QLabel(T.GATE_TITLE)
        title.setObjectName("gateTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel(T.GATE_SUBTITLE)
        subtitle.setObjectName("gateSub")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(title)
        root.addWidget(subtitle)

        cards = QWidget()
        cards_layout = QHBoxLayout(cards)
        cards_layout.setSpacing(14)
        pro = ModeCard("pro", "🧮", T.GATE_PRO_NAME, T.GATE_PRO_DESC, T.GATE_PRO_FEAT)
        pub = ModeCard("pub", "🌱", T.GATE_PUB_NAME, T.GATE_PUB_DESC, T.GATE_PUB_FEAT)
        pro.clicked.connect(self._choose)
        pub.clicked.connect(self._choose)
        cards_layout.addWidget(pro)
        cards_layout.addWidget(pub)
        root.addWidget(cards)

        self._remember = QCheckBox(T.GATE_REMEMBER)
        self._remember.setChecked(True)
        root.addWidget(self._remember, 0, Qt.AlignmentFlag.AlignCenter)

        skip = QPushButton(T.GATE_SKIP)
        skip.setObjectName("ghostButton")
        skip.clicked.connect(self.reject)
        root.addWidget(skip, 0, Qt.AlignmentFlag.AlignCenter)
        pro.setFocus()

    def _choose(self, mode: str) -> None:
        self._mode = mode
        self.accept()

    @property
    def mode(self) -> str | None:
        return self._mode

    @property
    def remember(self) -> bool:
        return self._remember.isChecked()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._mode = None
            self.reject()
            return
        super().keyPressEvent(event)
