import queue
import time

import numpy as np

from vins_audio.config.paths import MODEL_DIR
from vins_audio.models.denoising import NoiseStage


class Playback:
    def __init__(self):
        self.chunks: queue.Queue[np.ndarray] = queue.Queue(7)
        self.part: np.ndarray = np.empty(0, np.int32)
        self.waiting = True
        self.started = False
        self.skips = 0
        self.driver_skips = 0
        self.evictions = self.sent_frames = self.removed_frames = 0
        self.target = 3

    def next_chunk(self):
        return self.chunks.get_nowait()

    def refill_target(self):
        return min(5, self.target + 1)

    def send(self, audio):
        pcm = (np.clip(np.nan_to_num(audio), -0.999, 0.999) * 2147483647).astype(np.int32)
        if self.chunks.full():
            try:
                self.removed_frames += len(self.chunks.get_nowait())
                self.evictions += 1
                self.skips += 1
            except queue.Empty:
                pass
        self.chunks.put_nowait(pcm)
        self.sent_frames += len(pcm)

    def callback(self, data, frames, timing, status):
        data.fill(0)
        if status.output_underflow and not self.waiting:
            self.driver_skips += 1
        if self.waiting and self.chunks.qsize() < self.target:
            return
        self.waiting = False
        pos = 0
        while pos < frames:
            if not len(self.part):
                try:
                    self.part = self.next_chunk()
                    self.removed_frames += len(self.part)
                except queue.Empty:
                    self.waiting = True
                    self.target = self.refill_target()
                    self.skips += 1
                    return
            n = min(len(self.part), frames - pos)
            data[pos : pos + n, :] = self.part[:n, None]
            pos += n
            self.part = self.part[n:]

    @property
    def queued_frames(self):
        return max(0, self.sent_frames - self.removed_frames) + len(self.part)


class FastPlayback(Playback):
    """Align the first filtered sample to the KS output clock, independent of packet phase."""

    def __init__(self):
        super().__init__()
        self.target = 2
        self.start_at = None
        self.primed = False
        self.deadline = 0.0

    def prime(self, tick):
        self.deadline = time.perf_counter() + 0.007
        if not self.primed and self.start_at is not None and self.chunks.qsize() >= self.target:
            padding = max(0, round((self.start_at - tick) * 44100))
            self.part = np.zeros(min(padding, 1500), np.int32)
            self.primed = True

    def next_chunk(self):
        # A KS period is 16 ms. Allow a short late inference to finish before
        # declaring an underrun. The entire callback shares one wait budget.
        return self.chunks.get(timeout=max(0.0, self.deadline - time.perf_counter()))

    def refill_target(self):
        # Keep the two-block KS reserve across stalls. Increasing it on every
        # underrun permanently adds latency even after the overload has ended.
        return 2


class Output:
    """Each switch invalidates all queued audio, including partially played blocks."""

    def __init__(self, mode, auto_level=None, strength=None, volume=None):
        self.mode = mode
        self.auto_level = auto_level
        self.volume = volume
        self.noise = NoiseStage(MODEL_DIR, strength)
        self.current: tuple[int, Playback | None] = (-1, None)
        self.silent_start = False
        self.tick = None
        self.ks = False
        self.frames = 0
        self.evictions = self.starvations = self.driver_skips = self.flushes = 0

    def level_settings(self):
        # Read the switch once per block so the two controls stay exclusive.
        automatic = bool(self.auto_level is not None and self.auto_level.value)
        return automatic, 100 if automatic or self.volume is None else self.volume.value

    def switch(self, generation, fast=False):
        previous = self.current[1]
        if previous is not None:
            self.evictions += previous.evictions
            self.starvations += previous.skips - previous.evictions
            self.driver_skips += previous.driver_skips
            self.flushes += 1
        play = FastPlayback() if fast else Playback()
        self.current = (generation, play)
        return play

    def callback(self, data, frames, timing, status):
        self.frames += frames
        generation, play = self.current
        if self.ks:
            now = time.perf_counter()
            # Smooth scheduling jitter over a few device periods.
            tick = (
                now
                if self.tick is None or abs(now - self.tick) > 0.035
                else self.tick * 0.875 + now * 0.125
            )
            self.tick = tick + frames / 44100
        if play is None or generation != self.mode.value or self.current[1] is not play:
            data.fill(0)
            return
        if self.ks and isinstance(play, FastPlayback):
            play.prime(tick)
            if not play.primed:
                data.fill(0)
                return
        play.callback(data, frames, timing, status)
        if generation != self.mode.value or self.current[1] is not play:
            data.fill(0)
        elif not play.waiting and play.removed_frames:
            # Include digital silence. A clock tick or KS padding alone
            # cannot prove the consumer has taken a block of this generation.
            play.started = True
