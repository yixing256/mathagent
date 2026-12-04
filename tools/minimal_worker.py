"""tools/minimal_worker.py — 给 B 的最小线程样例（不需要网络、不需要密钥）。

只演示一件事：界面线程把活交给 QThread，工作线程只发信号，信号回到界面线程再改控件。
跑法（本机任意目录）：

    python tools/minimal_worker.py

期望输出两行 PASS，退出码 0。

一个必须记住的坑：主线程里**不要**调用 `worker.wait()`。一 wait 事件循环就停住，
信号送不到界面、`QTimer` 也不触发，看起来就像「点停止没反应」。让 `app.exec()` 跑，
用 `finished_with` 连 `app.quit()` 收尾。
"""

from __future__ import annotations

import sys
import time

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication


class Worker(QThread):
    """工作线程：慢活在这里干，界面只接收信号。"""

    delta = Signal(str)
    finished_with = Signal(str)

    def __init__(self, pieces: tuple[str, ...]) -> None:
        super().__init__()
        self._pieces = pieces
        self._stopped = False

    def stop(self) -> None:
        """界面点「停止」时调用；只置标志位，不去 kill 线程。"""
        self._stopped = True

    def run(self) -> None:
        for piece in self._pieces:
            if self._stopped:
                break
            time.sleep(0.05)
            self.delta.emit(piece)
        self.finished_with.emit("canceled" if self._stopped else "ok")


class Receiver(QObject):
    """模拟界面上的文字区。它只活在界面线程里。"""

    def __init__(self) -> None:
        super().__init__()
        self.text = ""
        self.done = ""

    @Slot(str)
    def on_delta(self, piece: str) -> None:
        self.text += piece

    @Slot(str)
    def on_finished(self, status: str) -> None:
        self.done = status


def main() -> int:
    app = QApplication(sys.argv)  # 不需要窗口，离屏也能跑
    ok = True

    # 场景一：正常流完
    receiver = Receiver()
    worker = Worker(("甲 2 批、", "乙 2 批，", "利润 10 万元。"))
    worker.delta.connect(receiver.on_delta)
    worker.finished_with.connect(receiver.on_finished)
    worker.finished_with.connect(app.quit)
    worker.start()
    app.exec()  # 让事件循环跑，信号才送得到
    if receiver.text == "甲 2 批、乙 2 批，利润 10 万元。" and receiver.done == "ok":
        print("PASS 正常流：", receiver.text)
    else:
        ok = False
        print("FAIL 正常流：", repr(receiver.text), repr(receiver.done))

    # 场景二：中途停止
    receiver2 = Receiver()
    worker2 = Worker(tuple("一二三四五六七八九十"))
    worker2.delta.connect(receiver2.on_delta)
    worker2.finished_with.connect(receiver2.on_finished)
    worker2.finished_with.connect(app.quit)
    worker2.start()
    QTimer.singleShot(120, worker2.stop)  # 事件循环在跑，这个定时才会触发
    app.exec()
    if receiver2.done == "canceled" and 0 < len(receiver2.text) < 10:
        print(f"PASS 中途停止：收到 {len(receiver2.text)} 个字后停下")
    else:
        ok = False
        print("FAIL 中途停止：", repr(receiver2.text), repr(receiver2.done))

    print("PySide6", __import__("PySide6").__version__)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
