"""Native assistant controls for the active provider and per-turn permissions."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QSize, Qt
from PySide6.QtGui import QFont, QPainter, QPaintEvent, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QLabel,
    QListView,
    QStackedLayout,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
)

from mathagent.app.i18n import zh_CN as T
from mathagent.app.views.orbit import Orbit, SkyBand
from mathagent.services.trials import Permission


class ModelSignal(QFrame):
    """Empty conversation header. No connection status is inferred from a preset."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("reviewSignal")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 8)
        layout.setSpacing(2)
        artwork = QStackedLayout()
        artwork.setStackingMode(QStackedLayout.StackingMode.StackAll)
        self.band = SkyBand()
        self.orbit = Orbit(compact=True)
        self.orbit.setMaximumHeight(82)
        artwork.addWidget(self.orbit)
        artwork.addWidget(self.band)
        layout.addLayout(artwork, 1)
        self.provider = QLabel()
        self.provider.setTextFormat(Qt.TextFormat.PlainText)
        self.provider.setObjectName("reviewProvider")
        self.provider.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.provider)
        hint = QLabel(T.REVIEW_WELCOME)
        hint.setObjectName("reviewPrompt")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

    def update_model(self, provider: str, access: str, index: int) -> None:
        self.band.index = (2, 5, 8)[index]
        self.band.update()
        name = self.provider.fontMetrics().elidedText(provider, Qt.TextElideMode.ElideMiddle, 202)
        self.provider.setText(f"{name}   /   {access}")


class _PermissionRows(QStyledItemDelegate):
    def __init__(self, view: QListView) -> None:
        super().__init__(view)
        self.view = view

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        painter.save()
        rect = self.view.visualRect(index)
        colors = self.view.palette()
        selected = self.view.selectionModel().isSelected(index)
        if selected:
            painter.fillRect(rect, colors.highlight())
            painter.fillRect(rect.left(), rect.top(), 3, rect.height(), colors.highlightedText())
        painter.setPen((colors.highlightedText() if selected else colors.text()).color())
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        title = QFont(self.view.font())
        title.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title)
        painter.drawText(rect.adjusted(15, 5, -8, -rect.height() // 2), align, str(index.data()))
        painter.setFont(self.view.font())
        painter.setOpacity(0.85)
        painter.drawText(
            rect.adjusted(15, rect.height() // 2, -8, -5),
            align,
            str(index.data(Qt.ItemDataRole.AccessibleDescriptionRole)),
        )
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return QSize(256, self.view.fontMetrics().height() * 2 + 18)


class PermissionPicker(QComboBox):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("reviewMode")
        self.setAccessibleName("本轮权限")
        self.setToolTip(T.REVIEW_MODE)
        view = QListView()
        view.setObjectName("reviewChoices")
        view.setMinimumWidth(278)
        self.setView(view)
        self.setItemDelegate(_PermissionRows(view))
        for permission in Permission:
            self.addItem(str(permission))
        self._kind = ""

    def describe(self, kind: str) -> str:
        role = Qt.ItemDataRole.AccessibleDescriptionRole
        if self._kind != kind:
            self._kind = kind
            edit = {"fit": T.REVIEW_EDIT_FIT, "dynamic": T.REVIEW_EDIT_PID}
            self.setItemData(0, T.REVIEW_TUNE.get(kind, T.REVIEW_WELCOME), role)
            self.setItemData(1, edit.get(kind, T.REVIEW_EDIT), role)
            self.setItemData(2, T.REVIEW_AUTO, role)
        return str(self.currentData(role))

    def wheelEvent(self, event: QWheelEvent) -> None:
        # Passing the wheel over a closed control must not authorize model changes.
        event.ignore()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self.palette().buttonText().color(), 1.4))
        painter.translate(self.width() - 13, self.height() // 2)
        painter.drawLine(-4, -2, 0, 2)
        painter.drawLine(0, 2, 4, -2)
        painter.end()
