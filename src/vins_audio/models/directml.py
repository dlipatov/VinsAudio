"""Optional DirectML acceleration for VoxLock 1.4.0, model revision v2."""

import logging

import numpy as np

from vins_audio.config.paths import flag
from vins_audio.models.stream import Stream, fit_sample
from vins_audio.models.validation import verify

BLOCK_MS = 24
# The model uses a 512-sample window, a 128-sample hop and 256 initial
# reflection samples. Three hops need 768 samples, including overlap.
HOPS = BLOCK_MS // 8
INPUT_SIZE = 512 + (HOPS - 1) * 128
FIRST_EXTRA_MS = 8


def available(root, rate):
    return rate == 48000 and not flag("CPU") and (root / "chunk.onnx").is_file()


class _DeviceDecoder:
    """Keep immutable conditioning and alternating recurrent tensors on DirectML."""

    def __init__(self, session, voice, shape):
        import onnxruntime as ort

        self.session = session
        self.condition = {
            key: ort.OrtValue.ortvalue_from_numpy(array, "dml", 0) for key, array in voice.items()
        }
        # A decoder belongs to exactly one stream. Never reuse the warm-up
        # state or overwrite the tensors that the current invocation reads.
        self.states = [
            tuple(
                ort.OrtValue.ortvalue_from_numpy(np.zeros(shape, "f"), "dml", 0) for _ in range(2)
            )
            for _ in range(2)
        ]
        frames = next(out.shape for out in session.get_outputs() if out.name == "frames")
        self.frames = np.empty(frames, "f")
        self.result = ort.OrtValue.ortvalue_from_numpy(self.frames)
        self.bindings = []
        self.index = 0
        for i in range(2):
            io = session.io_binding()
            for key, value in self.condition.items():
                io.bind_ortvalue_input(key, value)
            for key, src, dst in zip(("h", "c"), self.states[i], self.states[1 - i], strict=True):
                io.bind_ortvalue_input(key, src)
                io.bind_ortvalue_output(key + "_out", dst)
            io.bind_ortvalue_output("frames", self.result)
            self.bindings.append(io)

    @property
    def state(self):
        return self.states[self.index]

    def run(self, names, inputs):
        io = self.bindings[self.index]
        # The host waveform changes on every call, even if its address is reused.
        io.bind_cpu_input("wav", inputs["wav"])
        self.session.run_with_iobinding(io)
        io.synchronize_outputs()
        self.index = 1 - self.index
        return self.frames, *self.state


class GpuModel:
    def __init__(self, root, *, bind=True):
        import onnxruntime as ort

        ort.disable_telemetry_events()

        verify(root, "chunk.onnx")
        verify(root, "enroll.onnx")
        if "DmlExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("DirectML недоступен.")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.enroll = ort.InferenceSession(
            str(root / "enroll.onnx"), opts, providers=["CPUExecutionProvider"]
        )
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.add_free_dimension_override_by_name("S", INPUT_SIZE)
        opts.add_free_dimension_override_by_name("K", HOPS)
        self.chunk = ort.InferenceSession(
            str(root / "chunk.onnx"),
            opts,
            providers=["DmlExecutionProvider", "CPUExecutionProvider"],
        )
        if "DmlExecutionProvider" not in self.chunk.get_providers():
            raise RuntimeError("Не удалось запустить DirectML.")
        self.chunk.disable_fallback()
        self.state = tuple(next(i.shape for i in self.chunk.get_inputs() if i.name == "h"))
        self.binding = bind and not flag("NO_BINDING")
        self.warmed = False

    def _prepare(self, reference):
        decoder = _DeviceDecoder if self.binding else None
        if not self.warmed:
            # Compile kernels before opening the live path. Use a disposable
            # stream so the first real word starts with clean recurrent state.
            warm = Stream(self, reference, decoder_factory=decoder)
            for i in range(8):
                size = BLOCK_MS + (FIRST_EXTRA_MS if i == 0 else 0)
                data = warm.push(np.zeros(size * 16, np.float32))
                if not np.all(np.isfinite(data)):
                    raise RuntimeError("Ошибка проверки модели DirectML.")
            self.warmed = True
            del warm
        return Stream(self, reference, decoder_factory=decoder)

    def stream(self, sample):
        reference = fit_sample(sample)
        try:
            return self._prepare(reference)
        except Exception:
            if not self.binding:
                raise
            # Some drivers cannot allocate device OrtValues. Retry only
            # before the first live block, when there is no state to lose.
            logging.warning("DirectML binding unavailable, retrying standard inference")
            self.binding = self.warmed = False
        return self._prepare(reference)
