"""D 侧参考界面：给 B 看「怎么把解释接进来」的最小可运行版本。

要点只有一条：`ExplainService.explain()` 在工作线程里跑，结果通过信号回界面线程。
界面线程的槽里才允许碰控件——B 照这个骨架写，就不会在子线程里改 UI。

用法：
    .venv\\Scripts\\python -m tools.reference_ui            # 手动点「解释」
    .venv\\Scripts\\python -m tools.reference_ui --auto     # 启动后自动跑一次（截图用）
"""

from __future__ import annotations

import os
import sys

from mathagent.services.api import AI_API_VERSION, ExplainService, KeyringStore, build_client
from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

PROFILE = "openai-compatible"
ENV_KEY = "MATHAGENT_LLM_API_KEY_OPENAI_COMPATIBLE"
ENV_URL = "MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE"
ENV_MODEL = "MATHAGENT_LLM_MODEL_OPENAI_COMPATIBLE"


class ExplainWorker(QThread):
    """一次解释一个线程；它只发信号，不碰任何控件。"""

    delta = Signal(str)
    finished_with = Signal(object)

    def __init__(self, service: ExplainService, run: dict[str, object]) -> None:
        super().__init__()
        self._service = service
        self._run = run
        self._stopped = False

    def request_stop(self) -> None:
        self._stopped = True

    def run(self) -> None:
        outcome = self._service.explain(
            self._run,
            on_delta=self.delta.emit,
            should_stop=lambda: self._stopped,
        )
        self.finished_with.emit(outcome)


SAMPLE_OUTPUT = (("甲", 2.0, "批"), ("乙", 2.0, "批"))


class ReferenceWindow(QMainWindow):
    def __init__(self, auto: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(f"MathAgent · D 参考界面 (api v{AI_API_VERSION})")
        self.resize(880, 620)
        self._worker: ExplainWorker | None = None
        self._closing = False
        self._store = KeyringStore()

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.addWidget(self._build_settings())
        outer.addWidget(self._build_result())
        outer.addWidget(self._build_output())
        self.setCentralWidget(central)
        self._refresh_state()

        if auto:
            QTimer.singleShot(400, self.start_explain)

    # ---------- 界面 ----------

    def _build_settings(self) -> QGroupBox:
        box = QGroupBox("设置（保存后写进系统凭据管理器）")
        form = QFormLayout(box)
        self.url = QLineEdit(os.environ.get(ENV_URL, ""))
        self.url.setPlaceholderText("https://…（只写到这里，后面不要带路径）")
        self.model = QLineEdit(os.environ.get(ENV_MODEL, "deepseek-flash"))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.state = QLabel("")
        save = QPushButton("保存密钥")
        save.clicked.connect(self.save_key)

        form.addRow("服务地址", self.url)
        form.addRow("模型", self.model)
        form.addRow("密钥", self.key)
        form.addRow("", save)
        form.addRow("状态", self.state)
        return box

    def _build_result(self) -> QGroupBox:
        box = QGroupBox("结果（A 的记录；这里放一条看看）")
        layout = QVBoxLayout(box)
        self.table = QTableWidget(len(SAMPLE_OUTPUT), 3)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setHorizontalHeaderLabels(["变量", "取值", "单位"])
        for row, (name, amount, unit) in enumerate(SAMPLE_OUTPUT):
            for column, text in enumerate((name, f"{amount:g}", unit)):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        self.explain = QPushButton("解释这条结果")
        self.explain.clicked.connect(self.start_explain)
        self.stop = QPushButton("停止")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.request_stop)
        buttons.addWidget(self.explain)
        buttons.addWidget(self.stop)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return box

    def _build_output(self) -> QGroupBox:
        box = QGroupBox("解释（流式写入，来自工作线程的信号）")
        layout = QVBoxLayout(box)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlaceholderText("点上面的按钮，回答会一段一段出现在这里。")
        layout.addWidget(self.text)
        return box

    # ---------- 行为 ----------

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env[ENV_URL] = self.url.text().strip()
        env[ENV_MODEL] = self.model.text().strip()
        typed = self.key.text().strip()
        if typed:
            env[ENV_KEY] = typed
        return env

    def _service(self) -> ExplainService:
        model = self.model.text().strip()
        # 必须把 store 传进去：用户点「保存密钥」写的是系统凭据管理器，
        # 不传的话下一次 resolve() 只认环境变量，会一直说「还没有配置密钥」。
        return ExplainService(build_client("openai", model, self._env(), self._store))

    def save_key(self) -> None:
        secret = self.key.text().strip()
        if not secret:
            self.state.setText("先把密钥填进来。")
            return
        try:
            self._store.set(PROFILE, secret)
        except Exception as exc:
            self.state.setText(f"保存失败：{getattr(exc, 'user_message', exc)}")
            return
        self.key.clear()
        self._refresh_state()

    def _refresh_state(self) -> None:
        state, message = self._service().settings_state()
        hint = ""
        if state == "ready":
            saved = "" if self._env().get(ENV_KEY) else (self._store.get(PROFILE) or "").strip()
            if saved:
                # 只回显末尾四位，完整密钥不进界面（角色包 §4）
                hint = f"（已保存，结尾 {saved[-4:]}）"
            elif self._env().get(ENV_KEY):
                hint = "（来自环境变量）"
        self.state.setText(f"[{state}] {message}{hint}")

    def start_explain(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self.text.clear()
        self.explain.setEnabled(False)
        self.stop.setEnabled(True)

        run: dict[str, object] = {
            "run_id": "run-demo-1",
            "objective_text": "在机时限制下让利润最大",
            "status": "optimal",
            "values": {name: amount for name, amount, _ in SAMPLE_OUTPUT},
            "units": {name: unit for name, _, unit in SAMPLE_OUTPUT},
            "objective_value": 10.0,
            "objective_unit": "万元",
        }
        worker = ExplainWorker(self._service(), run)
        worker.delta.connect(self.text.insertPlainText)  # 信号 → 界面线程槽
        worker.finished_with.connect(self.on_finished)
        self._worker = worker
        worker.finished.connect(self._worker_finished)
        worker.start()

    def request_stop(self) -> None:
        if self._worker is not None:
            self._worker.request_stop()
            self.stop.setEnabled(False)

    def on_finished(self, outcome: object) -> None:
        status = getattr(outcome, "status", "?")
        code = getattr(outcome, "code", "")
        message = getattr(outcome, "user_message", "")
        suffix = f"（{code}）{message}" if code and message else ""
        self.text.appendPlainText(f"\n—— {status}{suffix}")
        self.explain.setEnabled(True)
        self.stop.setEnabled(False)

    def _worker_finished(self) -> None:
        if self._closing:
            self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._closing = True
            self.request_stop()
            event.ignore()
            return
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    window = ReferenceWindow(auto="--auto" in sys.argv)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
