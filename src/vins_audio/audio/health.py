"""Distinguish a missing stream from a failed model or a bad profile."""

import time


class DeviceLost(RuntimeError):
    """Retryable interruption of the selected audio route."""


class OutputWatchdog:
    def __init__(self) -> None:
        self.frames = 0
        self.last = time.monotonic()

    def check(self, frames: int) -> None:
        now = time.monotonic()
        if self.frames != frames:
            self.frames = frames
            self.last = now
        elif now - self.last >= 1.0:
            raise DeviceLost("Виртуальный выход перестал принимать звук.")
