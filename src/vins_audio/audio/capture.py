import queue

import numpy as np

from vins_audio.audio.health import DeviceLost


# PortAudio's blocking WASAPI reader can lose time between reads without
# reporting overflow. Always drain the device, including during inference.
class Capture:
    def __init__(self, rate):
        self.rate = rate
        self.pending: queue.Queue[np.ndarray] = queue.Queue(maxsize=256)
        self.frames_in = self.frames_out = 0
        self.overflows = self.dropped = 0
        self.backlog_resets = 0
        self.discarded_frames = 0
        self.part = None
        self.preparing = False

    def callback(self, data, frames, timing, status):
        if status.input_overflow:
            self.overflows += 1
        self.frames_in += frames
        try:
            # Never enqueue microphone content captured before the first
            # filtered output is running, even if a block spans readiness.
            self.pending.put_nowait(np.zeros_like(data) if self.preparing else data.copy())
        except queue.Full:
            self.frames_in -= frames
            self.dropped += 1

    def read(self, count, stop):
        if count <= 0:
            return None
        pieces = []
        while count:
            if stop.is_set():
                return None
            if self.part is None:
                try:
                    self.part = self.pending.get(timeout=0.5)
                except queue.Empty:
                    raise DeviceLost("Микрофон не передаёт звук. Проверь подключение.") from None
            used = min(len(self.part), count)
            pieces.append(self.part[:used])
            self.part = self.part[used:] if used < len(self.part) else None
            count -= used
            self.frames_out += used
        return np.concatenate(pieces, axis=0)

    def limit_delay(self, stop):
        backlog = self.frames_in - self.frames_out
        if backlog > self.rate * 0.4:
            # A prolonged stall must not make a live call lag indefinitely.
            discard = backlog - self.rate // 10
            if self.read(discard, stop) is None:
                return
            self.backlog_resets += 1
            self.discarded_frames += discard
            self.dropped += 1
