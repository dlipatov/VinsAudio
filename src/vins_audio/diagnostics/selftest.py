"""Offline release smoke test. Never open a microphone or playback stream."""

import multiprocessing as mp
import sys
import traceback


def _check_system_runtime() -> None:
    import ctypes
    from pathlib import Path

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetModuleHandleW.restype = ctypes.c_void_p
    buf = ctypes.create_unicode_buffer(32768)
    if not kernel.GetSystemDirectoryW(buf, len(buf)):
        raise ctypes.WinError(ctypes.get_last_error())
    system = Path(buf.value)
    for name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll"):
        handle = kernel.GetModuleHandleW(name)
        if not handle or not kernel.GetModuleFileNameW(ctypes.c_void_p(handle), buf, len(buf)):
            raise RuntimeError(f"Missing system library: {name}")
        if Path(buf.value) != system / name:
            raise RuntimeError(f"Unexpected runtime path: {buf.value}")


def _check(gpu: bool) -> None:
    import tkinter as tk

    import numpy as np
    import sounddevice as sd

    from vins_audio.audio.pipeline import Isolation
    from vins_audio.config.paths import MODEL_DIR
    from vins_audio.models.cpu import CpuModel
    from vins_audio.models.denoising import Baseline
    from vins_audio.models.directml import GpuModel
    from vins_audio.models.validation import manifest, verify
    from vins_audio.ui.widgets import theme
    from vins_audio.windows.tray import drop_icon, microphone

    sd.get_portaudio_version()
    root = tk.Tk()
    root.withdraw()
    theme(root)
    root.destroy()
    drop_icon(microphone((0, 120, 100)))
    for name in manifest():
        verify(MODEL_DIR, name)
    sample = np.sin(np.arange(48000, dtype=np.float32) * 0.09) * 0.15
    cleaned = Baseline(MODEL_DIR / "dpdfnet_baseline.onnx").process(sample[:960], 75)
    if cleaned.shape != (960,) or not np.isfinite(cleaned).all():
        raise RuntimeError("DPDFNet smoke test failed")
    for cls in [CpuModel, GpuModel] if gpu else [CpuModel]:
        pipeline = Isolation(cls(MODEL_DIR), sample, 48000, 44100)
        size = 1536 if cls is GpuModel else 2304
        pipeline.process(sample[:size])
        out = pipeline.process(sample[: 1152 if cls is GpuModel else 2304])
        if out is None or not len(out) or not np.isfinite(out).all():
            raise RuntimeError("VoxLock smoke test failed")
    if getattr(sys, "frozen", False):
        _check_system_runtime()


def _child(pipe, gpu: bool) -> None:
    try:
        _check(gpu)
    except Exception:
        pipe.send(traceback.format_exc())
    else:
        pipe.send("")


def run(gpu: bool = False) -> int:
    ctx = mp.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_child, args=(writer, gpu))
    process.start()
    writer.close()
    try:
        if not reader.poll(90):
            raise TimeoutError("Offline check timed out")
        message = reader.recv()
        process.join(10)
        if sys.stdout:
            print(message or "Offline self-test passed")
        return int(bool(message) or process.exitcode != 0)
    finally:
        if process.is_alive():
            process.terminate()
            process.join()
        reader.close()
        process.close()
