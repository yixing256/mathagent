"""Search the local archive without changing the active draft on preview."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from mathagent.app.services_bridge import WorkbenchJobs
from mathagent.app.views.orbit import SkyBand
from mathagent.services.chats import Entry, Thread, clean
from mathagent.services.resources import tokens_for

if TYPE_CHECKING:
    from mathagent.app.views.overlay import Assistant


class Archive(QDialog):
    def __init__(self, owner: Assistant, studio: bool) -> None:
        super().__init__(owner.w)
        self.owner = owner
        self.db = owner.db
        self.studio = studio
        self.scope = owner.conversation(studio).scope
        self.models = {m.key: m.name for m in owner.w.docs.book.models}
        self.colors = tokens_for(owner.w._vm.theme)
        self.setObjectName("chatArchive")
        title = "建模助手" if studio else "AI 助手"
        self.setWindowTitle(title + " · 本机对话")
        self.resize(864, 536)
        self.setMinimumSize(680, 400)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 18)
        root.setSpacing(12)
        head = QHBoxLayout()
        label = QLabel(title + "  /  对话历史")
        label.setObjectName("sheetHeading")
        head.addWidget(label)
        self.orbit = SkyBand()
        self.orbit.setFixedHeight(42)
        head.addWidget(self.orbit, 1)
        self.count = QLabel()
        self.count.setObjectName("inspectorSection")
        head.addWidget(self.count)
        root.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(14)
        left = QVBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索标题或对话内容")
        self.search.setClearButtonEnabled(True)
        left.addWidget(self.search)
        self.listing = QListWidget()
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.setAccessibleName("本机对话列表")
        left.addWidget(self.listing)
        row.addLayout(left, 2)
        right = QVBoxLayout()
        self.detail = QLabel()
        self.detail.setObjectName("sheetMeta")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setMinimumWidth(0)
        right.addWidget(self.detail)
        self.viewer = QTextBrowser()
        self.viewer.setObjectName("archiveText")
        self.viewer.setOpenLinks(False)
        self.viewer.document().setDocumentMargin(16)
        right.addWidget(self.viewer, 1)
        row.addLayout(right, 3)
        root.addLayout(row, 1)
        actions = QHBoxLayout()
        root.addLayout(actions)
        self.buttons = []
        for name, fn in [
            ("改名", self.rename),
            ("导出所选…", self.export),
            ("删除…", self.remove),
            ("继续对话", self.resume),
        ]:
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(fn)
            self.buttons.append(button)
            if fn == self.resume:
                actions.addStretch()
                button.setObjectName("focalAction")
            actions.addWidget(button)
        self.item: Thread | None = None
        self.items: list[Entry] = []
        self.jobs = WorkbenchJobs(self)
        self.jobs.failed.connect(self.read_failed)
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(120)
        self.delay.timeout.connect(self.refresh)
        self.search.textChanged.connect(self.queue_search)
        self.listing.currentRowChanged.connect(self.select)
        self.listing.itemActivated.connect(lambda _: self.resume())
        self.finished.connect(lambda: self.jobs.cancel())
        self.finished.connect(lambda: self.delay.stop())
        self.refresh()

    def read_failed(self, _: str) -> None:
        self.count.setText("读取失败")
        self.clear_preview("无法读取对话，请检查本机存储后重试。")

    def clear_preview(self, text: str) -> None:
        self.item = None
        self.detail.setText("仅保存在本机")
        self.viewer.setPlainText(text)
        for button in self.buttons:
            button.setEnabled(False)

    def queue_search(self) -> None:
        self.jobs.cancel()
        self.listing.clear()
        self.clear_preview("正在搜索…")
        self.delay.start()

    def refresh(self) -> None:
        query = self.search.text().strip()
        self.listing.clear()
        self.clear_preview("正在读取对话…")
        self.count.setText("读取中")
        db, scope = self.db, self.scope
        self.jobs.start(lambda stop: db.archive(scope, query, stop), self.populate)

    def populate(self, items: list[Entry]) -> None:
        self.items = items
        scope = "本机草稿" if self.scope[1] == self.owner.local else "当前工程"
        self.count.setText(f"{scope}   ·   {len(items)} 个对话")
        with QSignalBlocker(self.listing):
            self.listing.clear()
            for entry in items:
                model = self.model_name(entry)
                self.listing.addItem(entry.title + "\n" + entry.stamp[5:16] + "    " + model)
                self.listing.item(self.listing.count() - 1).setToolTip(entry.title + "\n" + model)
        if not items:
            self.clear_preview(
                "没有匹配的对话，请换个关键词。"
                if self.search.text()
                else "还没有对话。发送第一条消息后，就能在这里找到它。"
            )
        else:
            self.listing.setCurrentRow(0)

    def model_name(self, entry: Entry) -> str:
        if entry.scope[1] != self.scope[1]:
            return "以前的临时工作区"
        return self.models.get(entry.scope[2], "模型已移除" if entry.scope[2] else "未关联模型")

    def select(self, i: int) -> None:
        self.jobs.cancel()
        self.clear_preview("正在加载…")
        if i >= 0:
            entry, db = self.items[i], self.db
            self.orbit.index = i % 11
            self.orbit.update()
            self.jobs.start(lambda _: db.load(entry.scope, entry.key), self.preview)

    def preview(self, item: Thread) -> None:
        self.item = item
        entry = self.items[self.listing.currentRow()]
        name = self.model_name(entry)
        info = f"{name}   ·   {len(item.messages)} 条消息   ·   {entry.stamp[:16]}"
        self.detail.setToolTip(info)
        self.detail.setText(
            self.detail.fontMetrics().elidedText(
                info, Qt.TextElideMode.ElideMiddle, max(300, self.viewer.width() - 10)
            )
        )
        self.viewer.clear()
        cursor = self.viewer.textCursor()
        for role, text in item.messages:
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(self.colors["ws_trace" if role == "我" else "ws_accent"]))
            fmt.setFontWeight(600)
            cursor.insertText(role + "\n", fmt)
            cursor.insertText(text + "\n\n", QTextCharFormat())
        self.viewer.moveCursor(QTextCursor.MoveOperation.Start)
        for button in self.buttons:
            button.setEnabled(True)
        same = item.scope == self.scope
        can_switch = item.scope[1] == self.scope[1] and item.scope[2] in self.models
        button = self.buttons[-1]
        button.setText("继续对话" if same else "切换模型并继续" if can_switch else "仅供查看")
        button.setEnabled(same or can_switch)

    def resume(self) -> None:
        item = self.item
        owner = self.owner
        if not item or not self.buttons[-1].isEnabled() or owner.project != self.scope[1]:
            return
        if item.scope != owner.conversation(self.studio).scope:
            if not owner.w.docs.can_trial():
                self.detail.setText("请先完成参数编辑或等待任务结束。")
                return
            owner.w.docs.select(item.scope[2])
            owner.sync()
        if owner.conversation(self.studio).scope == item.scope:
            owner.resume(item, self.studio)
            if not self.studio and not owner.expanded:
                owner.toggle()
            self.accept()

    def rename(self) -> None:
        if self.item:
            name, ok = QInputDialog.getText(self, "重命名", "对话标题", text=self.item.title)
            if ok and clean(name):
                previous = self.item.title
                self.item.title = clean(name)[:80]
                try:
                    self.db.save(self.item)
                except (OSError, sqlite3.Error):
                    self.item.title = previous
                    self.detail.setText("改名失败，请检查本机存储后重试。")
                    return
                current = self.owner.conversation(self.studio)
                if self.item.key == current.key:
                    current.title = self.item.title
                self.refresh()

    def export(self) -> None:
        if self.item:
            name = QFileDialog.getSaveFileName(self, "仅导出本次对话", "对话.txt", "文本 (*.txt)")[
                0
            ]
            if name:
                try:
                    self.item.export(Path(name))
                except (OSError, ValueError) as error:
                    QMessageBox.warning(self, "导出失败", str(error))

    def remove(self) -> None:
        if (
            self.item
            and QMessageBox.question(self, "删除本机对话", "删除所选对话？此操作无法撤销。")
            == QMessageBox.StandardButton.Yes
        ):
            try:
                self.db.delete(self.item.scope, self.item.key)
            except (OSError, sqlite3.Error):
                self.detail.setText("删除失败，请检查本机存储后重试。")
                return
            if self.owner.conversation(self.studio).key == self.item.key:
                self.owner.resume(Thread(self.scope), self.studio)
            self.refresh()
