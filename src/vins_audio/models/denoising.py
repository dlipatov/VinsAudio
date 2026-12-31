"""Streaming DPDFNet Baseline at the native VoxLock output rate (16 kHz)."""

import hashlib
import math

import numpy as np

from vins_audio.models.stream import HOP as VOICE_HOP
from vins_audio.models.stream import RATE

MODEL = "dpdfnet_baseline.onnx"
SHA256 = "371d26182aff0e1e0d31354e24c81f79cd57458f5a7dd003fc10a7ebf64255e0"
HOP = 160
# This particular ONNX graph returns spectra four hops behind its input.
# One hop for overlap-add, one for variable input block boundaries.
DELAY = 6 * HOP
# After VoxLock all boundaries are on a 128-sample grid. The largest
# unprocessed remainder modulo 160 is 128, so both paths can start 32
# samples earlier. Keep the full reserve for unrestricted input lengths.
ALIGNMENT = math.gcd(VOICE_HOP, HOP)
VOICE_DELAY = DELAY - ALIGNMENT
WINDOW = np.sin(np.pi / 2 * np.sin(np.pi * (np.arange(320) + 0.5) / 320) ** 2).astype("f")


class Baseline:
    delay = DELAY

    def __init__(self, path, *, after_voxlock=False):
        # Keep inference runtime initialization out of the GUI.
        import onnxruntime as ort

        ort.disable_telemetry_events()
        if after_voxlock:
            self.delay = VOICE_DELAY

        model = path.read_bytes()
        if hashlib.sha256(model).hexdigest() != SHA256:
            raise ValueError("Неверная версия DPDFNet Baseline.")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"])
        meta = self.session.get_modelmeta().custom_metadata_map
        self.initial = np.zeros(int(meta["state_size"]), "f")
        for offset, key in [(0, "erb"), (int(meta["erb_norm_state_size"]), "spec")]:
            values = np.fromstring(meta[key + "_norm_init"], sep=",", dtype="f")
            self.initial[offset : offset + len(values)] = values
        self.reset()
        self.process(np.zeros(960, "f"), 100)
        self.reset()

    def reset(self):
        self.state = self.initial.copy()
        self.analysis = np.zeros(HOP, "f")
        self.tail = np.zeros(HOP, "f")
        self.pending = np.zeros(self.delay - 5 * HOP, "f")
        self.dry = np.zeros(self.delay, "f")
        self.mix = None

    def frame(self, x):
        spec = np.fft.rfft(x * WINDOW).astype("complex64", copy=False)
        inputs = {"spec": spec.view("f").reshape(1, 1, 161, 2), "state_in": self.state}
        enhanced, self.state = self.session.run(None, inputs)
        samples = np.fft.irfft(enhanced.ravel().view("complex64")).astype("f") * WINDOW
        out = self.tail + samples[:HOP]
        self.tail = samples[HOP:]
        return out

    def process(self, x, percent):
        """Return as many samples as supplied, even for an 8 ms initial block."""
        n = len(x)
        if not n:
            return x
        if self.delay == VOICE_DELAY and n % ALIGNMENT:
            raise ValueError("Unaligned VoxLock output")
        data = np.concatenate((self.analysis, x))
        count = (len(data) - HOP) // HOP
        blocks = [self.pending]
        for i in range(0, count * HOP, HOP):
            blocks.append(self.frame(data[i : i + 2 * HOP]))
        self.analysis = data[count * HOP :].copy()
        wet = np.concatenate(blocks)
        self.pending = wet[n:].copy()
        if not np.isfinite(wet).all():
            raise ValueError("Неверный сигнал DPDFNet.")
        dry = np.concatenate((self.dry, x))
        self.dry = dry[n:].copy()
        return self.blend(dry[:n], wet[:n], percent)

    def blend(self, dry, wet, percent):
        target = min(100, max(0, percent)) * 0.01
        mix = target
        if self.mix is not None and self.mix != target:
            mix = np.linspace(self.mix, target, len(dry), dtype="f")
        self.mix = target
        return dry * (1.0 - mix) + wet * mix


class NoiseStage:
    """Optional post-filter for VoxLock output. A failure removes only this stage."""

    latency_ms = VOICE_DELAY * 1000 / RATE

    def __init__(self, root, strength):
        self.path = root / MODEL
        self.strength = strength
        self.model = None
        self.error = ""

    def start(self):
        self.error = ""
        if self.strength is None or not self.strength.value:
            return None
        try:
            if self.model is None:
                self.model = Baseline(self.path, after_voxlock=True)
            else:
                self.model.reset()
            return self
        except Exception as exc:
            self.error = str(exc) or "Ошибка загрузки DPDFNet"
            return None

    def process(self, x):
        if self.model is not None:
            try:
                return self.model.process(x, self.strength.value)
            except Exception as exc:
                self.model = None
                self.error = str(exc) or "Ошибка обработки DPDFNet"
        return x
