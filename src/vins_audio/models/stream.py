"""Streaming adapter for VoxLock v2 ONNX graphs.

Adapted from Arbaz Siddiqui's VoxLock 1.4.0 (Apache-2.0). No download
or file dependencies. Only the enrolled, mono streaming path is supported.
"""

import numpy as np

RATE = 16000
HOP = 128
WINDOW = 512
PAD = WINDOW // 2
SAMPLE = 3 * RATE
WEIGHTS = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(WINDOW) / WINDOW)).astype(np.float32) ** 2


def fit_sample(sample: np.ndarray) -> np.ndarray:
    signal = np.asarray(sample, dtype=np.float32)[: 30 * RATE]
    if signal.ndim != 1 or len(signal) < SAMPLE:
        raise ValueError("Нужно минимум три секунды монофонической речи.")
    frames = len(signal) // 160
    powers = np.mean(signal[: frames * 160].reshape(frames, 160) ** 2, axis=1)
    start = int(np.convolve(powers, np.ones(SAMPLE // 160), "valid").argmax()) * 160
    return signal[start : start + SAMPLE]


class Stream:
    """Keep recurrent state and overlap-add tails between consecutive blocks."""

    def __init__(self, model, sample, *, decoder_factory=None):
        inputs = model.enroll.run(None, {"enroll": sample[None]})
        self.voice = dict(zip(("enroll_n", "k", "v"), inputs, strict=True))
        if decoder_factory is None:
            self.decoder = model.chunk
            self.hidden = np.zeros(model.state, np.float32)
            self.cell = np.zeros_like(self.hidden)
        else:
            self.decoder = decoder_factory(model.chunk, self.voice, model.state)
            self.hidden, self.cell = self.decoder.state
        self.pending = np.empty(0, np.float32)
        self.accum: np.ndarray = np.zeros(WINDOW, np.float32)
        self.norm: np.ndarray = np.zeros_like(self.accum)
        self.initial = True
        self.trim = PAD

    def push(self, chunk: np.ndarray) -> np.ndarray:
        data = np.concatenate((self.pending, chunk))
        if self.initial and len(data) > PAD:
            data = np.pad(data, (PAD, 0), mode="reflect")
            self.initial = False
        if data.size < WINDOW:
            self.pending = data
            return np.empty(0, np.float32)
        count = 1 + (len(data) - WINDOW) // HOP
        used = count * HOP
        self.pending = data[used:].copy()
        inputs = {
            **self.voice,
            "h": self.hidden,
            "c": self.cell,
            "wav": data[None, : used + WINDOW - HOP],
        }
        frames, self.hidden, self.cell = self.decoder.run(None, inputs)
        audio = np.pad(self.accum, (0, used))
        envelope = np.pad(self.norm, (0, used))
        for index, frame in enumerate(frames[0]):
            section = slice(index * HOP, index * HOP + WINDOW)
            audio[section] += frame
            envelope[section] += WEIGHTS
        self.accum = audio[used:].copy()
        self.norm = envelope[used:].copy()
        valid = slice(self.trim, used)
        self.trim = max(0, self.trim - used)
        # VoxLock's scale-invariant training produces inverted, roughly 2x output.
        return -0.5 * (audio[valid] / np.where(envelope[valid] > 1e-11, envelope[valid], 1.0))
