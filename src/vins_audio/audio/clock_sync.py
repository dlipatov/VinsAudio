"""Track independent endpoint clocks without splicing or dropping whole blocks."""

import math

import numpy as np


class ClockSync:
    """Hold the initial steady-state buffering time with a bounded rate trim.

    Sample the total queued duration after each block. This sum cancels most
    scheduling jitter when work moves from the input queue to the output queue.
    Measure in audio seconds so frame size changes do not bias the controller.
    """

    def __init__(self, rate: int):
        self.rate = rate
        self.age = 0.0
        self.duration = 0.0
        self.total = 0.0
        self.reference: float | None = None
        self.trim = 0.0
        self.phase = 0.0
        self.history = np.zeros(3, dtype=np.float32)

    def update(self, frames: int, buffered: float) -> None:
        seconds = frames / self.rate
        self.age += seconds
        if self.age < 0.5:
            return
        self.total += seconds * buffered
        self.duration += seconds
        if self.duration < 2:
            return
        average = self.total / self.duration
        self.total = self.duration = 0.0
        if self.reference is None:
            self.reference = average
        # A sustained 8 ms offset asks for a 0.1% correction. Do not chase
        # individual late packets. Avoid large pitch changes under overload.
        requested = min(0.001, max(-0.001, (average - self.reference) / 8))
        self.trim += 0.5 * (requested - self.trim)

    def process(self, samples: np.ndarray) -> np.ndarray:
        """Continuous cubic interpolation with two samples of fixed delay."""
        if not len(samples):
            return samples
        data = np.concatenate((self.history, samples))
        self.history = data[-3:].copy()
        step = 1.0 + self.trim
        count = math.ceil((len(samples) - self.phase) / step)
        positions = self.phase + step * np.arange(count)
        self.phase += count * step - len(samples)
        # Roundoff at a block boundary must not select a sample from the end.
        self.phase = max(0.0, self.phase)
        i = np.minimum(positions.astype(np.intp), len(samples) - 1)
        t = (positions - i).astype("f")
        a, b, c, d = data[i], data[i + 1], data[i + 2], data[i + 3]
        return b + (t / 6) * (
            (c - a) * 3 + (c + a - 2 * b) * 3 * t + (d - a + 3 * (b - c)) * (t * t - 1)
        )
