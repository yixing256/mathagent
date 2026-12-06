"""python -m mathagent 入口（AGENTS.md §3 固定命令）。

只负责创建 QApplication、显式设置中文字体并装配主窗口；
所有数值计算与文件 IO 都不在 GUI 线程（00-base.md §6）。
"""

from __future__ import annotations

import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from mathagent.app.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MathAgent")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
