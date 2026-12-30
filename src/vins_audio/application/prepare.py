"""Prepare one worker without opening devices or reading the user's profile.

This module is a spawn entry point. Keep the GUI and PortAudio imports out of
the idle process so the device list is fresh when a session actually starts.
"""

import logging
import multiprocessing as mp
from concurrent.futures import ThreadPoolExecutor


def build_model(rate):
    import numpy as np

    from vins_audio.config.paths import MODEL_DIR
    from vins_audio.models import directml
    from vins_audio.models.cpu import CpuModel

    if directml.available(MODEL_DIR, rate):
        model = directml.GpuModel(MODEL_DIR)
        # Compile and exercise the fixed shapes with disposable state.
        # The real enrollment is always performed after activation.
        model.stream(np.zeros(48000, dtype="f"))
        return model
    return CpuModel(MODEL_DIR)


def wait_request(reader, stop):
    parent = mp.parent_process()
    while not stop.is_set() and parent is not None and parent.is_alive():
        if reader.poll(0.1):
            try:
                return reader.recv()
            except EOFError:
                break
    return None


def get_worker():
    from vins_audio.audio.worker import audio_worker

    return audio_worker


def standby_worker(reader, stop, events, mode, controls, rate, ready):
    def prepare():
        try:
            return build_model(rate)
        except Exception as exc:
            # Keep the normal error reporting and GPU fallback in the active worker.
            logging.warning("Model preparation failed: %s", type(exc).__name__)
            return None
        finally:
            ready.set()

    with reader, ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(prepare)
        request = wait_request(reader, stop)
        if not request or stop.is_set():
            return
        profile, mic, target, expected = request
        if not profile:
            return
        audio_worker = get_worker()
        model = future.result()
    if not stop.is_set():
        audio_worker(
            stop,
            events,
            False,
            profile,
            mic,
            target,
            mode,
            None,
            *controls,
            expected,
            preloaded=model,
        )
