import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from vins_audio.application.recovery import Streaming
from vins_audio.audio import worker
from vins_audio.audio.devices import STEAM, Devices
from vins_audio.audio.pipeline import Downsample48
from vins_audio.audio.playback import Output
from vins_audio.profiles.storage import SIZE, Profiles


def endpoint(name, index, input_channels=0, output_channels=0, rate=48000, host=0):
    return dict(
        name=name,
        index=index,
        hostapi=host,
        max_input_channels=input_channels,
        max_output_channels=output_channels,
        default_samplerate=rate,
    )


def devices(*items):
    return Devices(items, [{"name": "Windows WASAPI"}, {"name": "MME"}])


class ProfilesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Profiles(folder.name)
        self.signal = (0.1 * np.sin(0.1 * np.arange(SIZE))).astype("f")

    def test_roundtrip(self):
        key = self.store.save("Дом", self.signal)
        self.store.select("Вход", "Выход", key)
        other = Profiles(self.store.root)
        self.assertEqual(other.load(), dict(mic="Вход", output="Выход", profile=key))
        self.assertEqual(other.choices()[key], "Дом")
        np.testing.assert_allclose(other.read(key), self.signal, atol=0.00002)
        with self.assertRaises(ValueError):
            other.save("Дом", self.signal / 2)
        np.testing.assert_allclose(other.read(key), self.signal, atol=0.00002)

    def test_invalid(self):
        for name in ["../sample", " ", "COM1", "AUX", "C:sample"]:
            with self.assertRaises(ValueError):
                self.store.save(name, self.signal)
        for data in [np.zeros(SIZE), np.ones(SIZE), self.signal[:100]]:
            with self.assertRaises(ValueError):
                self.store.save("Test", data)
        with self.assertRaises(ValueError):
            self.store.read("../missing.wav")
        self.assertFalse(self.store.choices())

    def test_recorder_uses_only_input(self):
        mic = endpoint("А", 42, 2)
        buffer = bytearray(SIZE * 4)

        def fake_input(**kwargs):
            from contextlib import nullcontext

            self.assertEqual(kwargs["device"], 42)
            samples = np.repeat(self.signal, 3)[:, None]
            kwargs["callback"](samples, len(samples), None, SimpleNamespace(input_overflow=False))
            return nullcontext()

        run = worker.run
        stop = threading.Event()
        stop.wait = lambda _: False
        with patch.dict(
            run.__globals__,
            devices=lambda: devices(mic),
            sd=SimpleNamespace(InputStream=fake_input),
        ):
            run(stop, lambda _: None, False, "", "А", "", None, buffer)
        np.testing.assert_allclose(
            np.frombuffer(buffer, "f")[50:-50], self.signal[50:-50], atol=0.009
        )


class RoutingTest(unittest.TestCase):
    def test_routes(self):
        catalog = devices(
            endpoint("USB", 3, 2),
            endpoint("USB", 12, 2, host=1),
            endpoint("Mic (" + STEAM + ")", 4, 1, rate=44100),
            endpoint("Speakers (" + STEAM + ")", 5, 0, 2),
            endpoint("Headphones (USB)", 2, 0, 2),
            endpoint("CABLE Output (VB-Audio Virtual Cable)", 7, 2),
            endpoint("CABLE Input (VB-Audio Virtual Cable)", 8, 0, 2),
        )
        self.assertEqual(catalog.source("USB")["index"], 3)
        self.assertEqual(len(catalog.routes), 2)
        self.assertEqual(catalog.destination("Mic (" + STEAM + ")"), (5, 44100, 1, True))
        self.assertEqual(
            catalog.destination("CABLE Output (VB-Audio Virtual Cable)"), (8, 48000, 2, False)
        )
        with self.assertRaises(ValueError):
            catalog.destination("Headphones (USB)")
        with self.assertRaises(ValueError):
            catalog.source("Mic (" + STEAM + ")")

    def test_steam_wave_selection(self):
        find = worker.steam_wave_device
        wave = endpoint("Speakers (Steam Streaming Microphone Wave)", 39, 0, 8)
        devices = [
            endpoint("Speakers (Steam Streaming Speakers Wave)", 40, 0, 8),
            endpoint("Mic (Steam Streaming Microphone Wave)", 38, 8),
            wave,
        ]
        api = SimpleNamespace(
            query_devices=lambda: devices, query_hostapis=lambda: [dict(name="Windows WDM-KS")]
        )
        with patch.dict(find.__globals__, sd=api):
            self.assertEqual(find(), 39)
            devices.append(dict(wave, index=55))
            self.assertIsNone(find())
            devices.clear()
            self.assertIsNone(find())

    def test_fast_playback_preserves_every_sample(self):
        mode = SimpleNamespace(value=0)
        output = Output(mode)
        play = output.switch(0, fast=True)
        status = SimpleNamespace(output_underflow=False)
        signal = np.linspace(-0.4, 0.4, 1234, dtype="f")
        for piece in np.array_split(signal, 3):
            play.send(piece)
        play.start_at = 1 + 176 / 44100
        play.prime(1)
        data = np.zeros((1410, 1), "i")
        for part in np.split(data, 2):
            output.callback(part, len(part), None, status)
        self.assertFalse(data[:176].any())
        np.testing.assert_array_equal(data[176:, 0], (signal * 2147483647).astype("i"))
        self.assertEqual(play.skips, 0)

    def test_fast_playback_waits_for_two_blocks(self):
        output = Output(SimpleNamespace(value=0))
        output.ks = True
        play = output.switch(0, fast=True)
        play.start_at = 0
        data = np.ones((100, 1), "i")
        status = SimpleNamespace(output_underflow=False)
        play.send(np.ones(710, "f") * 0.1)
        output.callback(data, len(data), None, status)
        self.assertFalse(data.any())
        self.assertFalse(play.primed)
        play.send(np.ones(710, "f") * 0.1)
        output.callback(data, len(data), None, status)
        self.assertTrue(play.primed)
        self.assertTrue(data.all())
        self.assertEqual(play.skips, 0)

    def test_fast_output_failure_returns_to_wasapi(self):
        prepare = worker.prepare_fast_output
        closed = []

        def fail():
            raise RuntimeError("KS unavailable")

        gpu = SimpleNamespace(available=lambda *a: True, GpuModel=lambda *a: None)
        stream = SimpleNamespace(start=fail, close=lambda: closed.append(True))
        mode = SimpleNamespace(value=0)
        output = Output(mode)
        with (
            patch.dict("os.environ", VOXLOCK_COMPAT="0"),
            patch.dict(
                prepare.__globals__,
                steam_wave_device=lambda: 39,
                voice_gpu=gpu,
                profiles=SimpleNamespace(read=lambda name: None),
                Isolation=lambda *a: None,
                sd=SimpleNamespace(OutputStream=lambda **kw: stream),
            ),
        ):
            self.assertIsNone(prepare(endpoint("USB", 3, 2), "sample", lambda s: None, output))
        self.assertEqual(closed, [True])

    def test_ambiguous_or_missing(self):
        catalog = devices(
            endpoint("USB", 3, 2), endpoint("USB", 4, 2), endpoint(STEAM, 2, 1, rate=44100)
        )
        with self.assertRaises(ValueError):
            catalog.source("USB")
        with self.assertRaises(ValueError):
            catalog.destination(STEAM)

    def test_discard_raw_audio(self):
        mode = SimpleNamespace(value=1)
        output = Output(mode)
        play = output.switch(1)
        data = np.zeros((20, 2), "i")
        status = SimpleNamespace(output_underflow=False)
        for _ in range(3):
            play.send(np.ones(50, "f") * 0.1)
        output.callback(data, len(data), None, status)
        self.assertTrue(data.all())
        mode.value = 2
        output.callback(data, len(data), None, status)
        self.assertFalse(data.any())
        output.switch(2)
        output.callback(data, len(data), None, status)
        self.assertFalse(data.any())

    def test_gpu_fallback(self):
        load = worker.load_model

        def failed(_):
            raise RuntimeError("No DML device")

        gpu = SimpleNamespace(available=lambda *a: True, GpuModel=failed)
        with patch.dict(load.__globals__, voice_gpu=gpu, cpu_model=lambda update: "CPU"):
            self.assertEqual(load(48000, lambda _: None), "CPU")

    def test_gpu_frame_alignment(self):
        gpu = worker.voice_gpu
        down = Downsample48()
        buffered = 256  # initial reflection padding
        for i in range(8):
            ms = gpu.BLOCK_MS + (gpu.FIRST_EXTRA_MS if i == 0 else 0)
            buffered += len(down.resample_chunk(np.zeros(48 * ms, "f")))
            self.assertEqual(buffered, gpu.INPUT_SIZE)
            buffered -= gpu.HOPS * 128
        self.assertEqual(buffered, 384)

    def test_live_switch(self):
        self.check_live_switch(False)

    def test_gpu_error_keeps_filter_active(self):
        self.check_live_switch(True)

    def check_live_switch(self, simulate_failure):
        # Feed the callback on demand. A silent model distinguishes filtered and raw paths.
        stop = threading.Event()
        mode = SimpleNamespace(value=0)
        output = Output(mode)
        result = []

        class Source:
            active = True

            def __init__(self, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

        class Capture:
            callback = None
            frames_in = frames_out = 0
            dropped = overflows = 0

            def __init__(self, rate):
                pass

            def limit_delay(self, stop):
                pass

            def read(self, n, stop):
                return np.full((n, 1), 0.25, dtype="f")

        def status(message):
            if isinstance(message, Streaming):
                chunk = output.current[1].chunks.get_nowait()
                result.append(float(np.max(chunk)) / 2147483647)
                mode.value += 1
                if len(result) == 3:
                    stop.set()

        model = SimpleNamespace(stream=lambda _: SimpleNamespace(push=np.zeros_like))
        process = worker.process_mic

        class BrokenGPU(worker.voice_gpu.GpuModel):
            def __init__(self):
                self.calls = 0

            def stream(self, sample):
                return SimpleNamespace(push=self.push)

            def push(self, data):
                self.calls += 1
                raise RuntimeError("GPU device lost")

        first_model = BrokenGPU() if simulate_failure else model
        with patch.dict(
            process.__globals__,
            Capture=Capture,
            load_model=lambda *a: first_model,
            cpu_model=lambda update: model,
            profiles=SimpleNamespace(read=lambda name: np.ones(SIZE, "f")),
            sd=SimpleNamespace(InputStream=Source),
            mp=SimpleNamespace(parent_process=lambda: SimpleNamespace(is_alive=lambda: True)),
        ):
            process(stop, status, output, Source(), endpoint("USB", 3, 2), 44100, "sample", None)
        if simulate_failure:
            self.assertEqual(first_model.calls, 1)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0], 0)
        self.assertGreater(result[1], 0.2)
        self.assertEqual(result[2], 0)
