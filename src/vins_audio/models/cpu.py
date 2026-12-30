"""INT8 fallback using the CPU provider of the same ONNX Runtime as DirectML."""

from pathlib import Path

from .stream import Stream, fit_sample
from .validation import verify


class CpuModel:
    def __init__(self, root: Path):
        import onnxruntime as ort

        ort.disable_telemetry_events()

        options = ort.SessionOptions()
        options.intra_op_num_threads = 5
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")

        def session(name):
            return ort.InferenceSession(
                str(verify(root, name)), options, providers=["CPUExecutionProvider"]
            )

        self.enroll = session("enroll.onnx")
        self.chunk = session("chunk_int8.onnx")
        self.state = tuple(next(i.shape for i in self.chunk.get_inputs() if i.name == "h"))

    def stream(self, sample):
        return Stream(self, fit_sample(sample))
