"""python -m mathagent 入口（AGENTS.md §3 固定命令）。

只负责创建 QApplication、显式设置中文字体并装配主窗口；
所有数值计算与文件 IO 都不在 GUI 线程（00-base.md §6）。
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QLibraryInfo, QTranslator
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from mathagent.services.resources import resource_path


def configure_application(app: QApplication) -> None:
    """应用级配置（显式中文字体，10-role-ui.md §4）。

    单独成函数便于冒烟测试在不进入事件循环的情况下验证字体设置。
    """
    app.setApplicationName("MathAgent")
    if app.findChild(QTranslator, "qtBaseChinese") is None:
        translator = QTranslator(app)
        translator.setObjectName("qtBaseChinese")
        directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if translator.load("qtbase_zh_CN", directory):
            app.installTranslator(translator)
    app.setWindowIcon(QIcon(str(resource_path("icons", "mathagent.ico"))))
    app.setFont(QFont("Microsoft YaHei UI", 10))


def main() -> int:
    if sys.argv[1:] == ["--solver-worker"]:
        from mathagent.services.solver_worker import main as run_worker

        return run_worker()
    from mathagent.app.workspace_window import WorkspaceWindow

    app = QApplication(sys.argv)
    configure_application(app)
    window = WorkspaceWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
