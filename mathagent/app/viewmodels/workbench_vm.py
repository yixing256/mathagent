"""工作台视图模型：只持有状态并广播信号，禁止持有 QWidget。

对应 10-role-ui.md §1（app/viewmodels 放状态与信号）与 §4（三态齐全）。
"""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import QObject, Signal

Mode = Literal["pro", "pub"]
Theme = Literal["light", "dark"]
RunState = Literal["idle", "running", "done", "cancel", "error"]


class WorkbenchViewModel(QObject):
    """界面状态的唯一来源；所有变更都通过 set_* 发出信号。"""

    themeChanged = Signal(str)
    modeChanged = Signal(str)
    paneChanged = Signal(str)
    statusChanged = Signal(str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._theme: Theme = "light"
        self._mode: Mode = "pro"
        self._pane: str = "model"
        self._state: RunState = "idle"
        self._message: str = ""

    @property
    def theme(self) -> Theme:
        return self._theme

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def pane(self) -> str:
        return self._pane

    @property
    def state(self) -> RunState:
        return self._state

    @property
    def message(self) -> str:
        return self._message

    def set_theme(self, theme: Theme) -> None:
        if theme not in ("light", "dark"):
            raise ValueError(f"未知主题：{theme!r}")
        if theme == self._theme:
            return
        self._theme = theme
        self.themeChanged.emit(theme)

    def set_mode(self, mode: Mode) -> None:
        if mode not in ("pro", "pub"):
            raise ValueError(f"未知模式：{mode!r}")
        if mode == self._mode:
            return
        self._mode = mode
        self.modeChanged.emit(mode)

    def set_pane(self, pane: str) -> None:
        if pane == self._pane:
            return
        self._pane = pane
        self.paneChanged.emit(pane)

    def set_status(self, state: RunState, message: str = "") -> None:
        self._state = state
        self._message = message
        self.statusChanged.emit(state, message)
