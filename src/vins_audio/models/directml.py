"""Optional DirectML acceleration for VoxLock 1.4.0, model revision v2."""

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


class GpuModel:
    def __init__(self, root):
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
        self.warmed = False

    def stream(self, sample):
        reference = fit_sample(sample)
        if not self.warmed:
            # Compile kernels before opening the live path. Use a disposable
            # stream so the first real word starts with clean recurrent state.
            warm = Stream(self, reference)
            for i in range(8):
                size = BLOCK_MS + (FIRST_EXTRA_MS if i == 0 else 0)
                data = warm.push(np.zeros(size * 16, np.float32))
                if not np.all(np.isfinite(data)):
                    raise RuntimeError("Ошибка проверки модели DirectML.")
            self.warmed = True
        return Stream(self, reference)
