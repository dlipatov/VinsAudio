import numpy as np
import soxr

from vins_audio.diagnostics.timing import Timing
from vins_audio.models.denoising import NoiseStage
from vins_audio.processing.interfaces import AudioBlock


class Downsample48:
    # 48 kHz -> 16 kHz. A continuous anti-aliasing FIR keeps output blocks
    # uniform. Carry the last 96 input samples across consecutive calls.
    def __init__(self):
        h = np.sinc((np.arange(97) - 48) * 2 * 7000 / 48000) * np.kaiser(97, 7.5)
        self.taps = (h / h.sum()).astype(np.float32)
        self.history = np.zeros(96, np.float32)
        self.phase = 0

    def resample_chunk(self, x):
        data = np.concatenate((self.history, x))
        self.history = data[-96:].copy()
        start = self.phase
        self.phase = (start - len(x)) % 3
        return np.convolve(data, self.taps, mode="valid")[start::3].copy()


class Isolation:
    def __init__(self, model, sample, rate, out_rate):
        self.model, self.sample = model, sample
        self.rate, self.out_rate = rate, out_rate
        self.noise: NoiseStage | None = None
        self.timing: Timing | None = None
        self.reset()

    def reset(self) -> None:
        rate, out_rate = self.rate, self.out_rate
        self.voice = self.model.stream(self.sample) if self.model is not None else None
        if self.noise is not None:
            self.noise = self.noise.start()
        self.down = (
            Downsample48() if rate == 48000 else soxr.ResampleStream(rate, 16000, 1, quality="LQ")
        )
        self.up = soxr.ResampleStream(16000, out_rate, 1, quality="QQ")

    @property
    def latency_ms(self) -> float:
        # Only delays represented by leading samples. The TSE buffers frames
        # internally and trims its own start padding, so do not crop it twice.
        return (1.0 if self.rate == 48000 else 0.0) + (self.noise.latency_ms if self.noise else 0.0)

    def process(self, src: AudioBlock) -> AudioBlock | None:
        x = self.down.resample_chunk(np.ascontiguousarray(src))
        if self.timing:
            self.timing.mark("downsample")
        if not len(x):
            return None
        y = self.voice.push(x) if self.voice is not None else x
        if self.timing:
            self.timing.mark("isolation")
        if len(y):
            if self.noise is not None:
                y = self.noise.process(y)
                if self.timing:
                    self.timing.mark("denoise")
            result = self.up.resample_chunk(y)
            if self.timing:
                self.timing.mark("upsample")
            return result
        return None

    def finish(self) -> AudioBlock:
        # Drain the TSE, both resamplers and DPDFNet using whole blocks.
        # DirectML uses a fixed graph with exactly 3 hops per call.
        size = round(self.rate * 0.024)
        tail = [self.process(np.zeros(size, dtype="f")) for _ in range(12)]
        return np.concatenate([block for block in tail if block is not None])

    def close(self) -> None:
        self.voice = None
        self.noise = None
        self.model = self.sample = None
