"""Transient display only. Never put a reasoning stream into a run or a follow-up."""

from __future__ import annotations

import string
import time
from collections.abc import Callable

from mathagent.ai.redact import redact


class ThinkingPreview:
    def __init__(self, publish: Callable[[str], None] | None):
        self.publish = publish
        self.text = ""
        self.last = 0.0

    def push(self, delta: str) -> None:
        if self.publish is None or len(self.text) >= 16000:
            return
        self.text += delta[: 16000 - len(self.text)]
        now = time.monotonic()
        if now - self.last >= 0.08:
            # Do not expose a partial credential/phone split between SSE frames.
            ready = self.text.rstrip(string.ascii_letters + string.digits + "._+-")
            self.last = now
            if ready:
                self.publish(redact(ready))

    def finish(self) -> None:
        if self.publish and self.text:
            self.publish(redact(self.text) + ("…（显示上限）" if len(self.text) >= 16000 else ""))
