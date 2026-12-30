"""Offline release gates. Use only generated PCM and temporary directories."""

import json
import threading
import wave
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from vins_audio.application.controller import Controller
from vins_audio.audio import worker
from vins_audio.audio.capture import Capture
from vins_audio.audio.file_io import render, wave_pair
from vins_audio.audio.pipeline import Isolation
from vins_audio.audio.playback import Playback
from vins_audio.config.migrations import migrate
from vins_audio.config.paths import MODEL_DIR, flag
from vins_audio.config.settings import read_settings
from vins_audio.models.cpu import CpuModel
from vins_audio.models.directml import GpuModel
from vins_audio.models.stream import fit_sample
from vins_audio.models.validation import verify
from vins_audio.profiles.storage import SIZE, STEREO_PROFILE, Profiles


def tone(size):
    return (0.1 * np.sin(np.arange(size) * 0.11)).astype("f")


def test_migration_preserves_both_stores(tmp_path):
    source = tmp_path / "source"
    samples = source / "Samples"
    samples.mkdir(parents=True)
    name = "USB-20000101-000000.wav"
    config = {
        "mic": "A",
        "output": "B",
        "volume": "95",
        "profile": name,
        "noise": "on",
        "auto_level": "off",
        "intensity": "84",
    }
    path = samples / "settings.json"
    path.write_text(json.dumps(config))
    with wave.open(str(source / name), "wb") as target:
        target.setparams((2, 4, 48000, 0, "NONE", ""))
        target.writeframes((tone(48000 * 10) * 2147483647).astype("<i4").tobytes())
    with wave.open(str(samples / "Office.wav"), "wb") as target:
        target.setparams((1, 2, 16000, 0, "NONE", ""))
        target.writeframes((tone(SIZE) * 32767).astype("<i2").tobytes())
    store = Profiles(tmp_path / "new")
    assert migrate(source, store.root) == 2
    assert store.load() == dict(config, profile=STEREO_PROFILE)
    assert store.choices()[STEREO_PROFILE] == "Исходная стереозапись"
    assert store.read(STEREO_PROFILE).shape == (48000,)
    assert store.read("Office.wav").size == SIZE
    store.select("new", "test", "Office.wav")
    assert migrate(source, store.root) == 0
    assert store.load()["mic"] == "new"
    assert json.loads(path.read_text()) == config
    assert (source / name).read_bytes() == (store.root / STEREO_PROFILE).read_bytes()
    with pytest.raises(ValueError):
        migrate(tmp_path / "missing", store.root)


@pytest.mark.parametrize("collision", [False, True])
def test_import_reserved_profile_name(tmp_path, collision):
    samples = tmp_path / "source" / "Samples"
    samples.mkdir(parents=True)
    (samples / "settings.json").write_text(json.dumps({"profile": STEREO_PROFILE}))
    with wave.open(str(samples / STEREO_PROFILE), "wb") as target:
        target.setparams((1, 2, 16000, 0, "NONE", ""))
        target.writeframes((tone(SIZE) * 32767).astype("<i2").tobytes())

    if collision:
        (samples / "original (imported).wav").write_bytes((samples / STEREO_PROFILE).read_bytes())
    store = Profiles(tmp_path / "destination")
    assert migrate(samples.parent, store.root) == (2 if collision else 1)
    selected = store.load()["profile"]
    assert selected == ("original (imported 2).wav" if collision else "original (imported).wav")
    assert store.read(selected).size == SIZE
    assert migrate(samples.parent, store.root) == 0


@pytest.mark.parametrize(
    "data", [[], {"schema": 999}, {"profile": True}, {"schema": 1, "settings": None}]
)
def test_bad_settings(tmp_path, data):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        read_settings(f)


def test_short_and_loud_reference():
    with pytest.raises(ValueError):
        fit_sample(tone(47999))
    reference = tone(48000)
    np.testing.assert_array_equal(fit_sample(np.pad(reference, (16000, 0))), reference)


def test_missing_or_damaged_model(tmp_path):
    import shutil

    shutil.copyfile(MODEL_DIR / "manifest.json", tmp_path / "manifest.json")
    for content in [None, b"x", bytes((MODEL_DIR / "enroll.onnx").stat().st_size)]:
        if content is not None:
            (tmp_path / "enroll.onnx").write_bytes(content)
        with pytest.raises(ValueError):
            verify(tmp_path, "enroll.onnx")


def test_flags(monkeypatch):
    monkeypatch.delenv("VINS_AUDIO_CPU", raising=False)
    monkeypatch.setenv("VOXLOCK_CPU", "1")
    assert flag("CPU")
    monkeypatch.setenv("VINS_AUDIO_CPU", "0")
    assert not flag("CPU")


def test_capture_backpressure():
    capture = Capture(1000)
    stop = threading.Event()
    for _ in range(260):
        capture.callback(np.zeros((10, 1), "f"), 10, None, SimpleNamespace(input_overflow=True))
    assert capture.overflows == 260 and capture.dropped == 4
    capture.limit_delay(stop)
    assert capture.frames_in - capture.frames_out == 100
    assert capture.read(100, stop).shape == (100, 1)
    stop.set()
    assert capture.read(10, stop) is None
    assert capture.read(0, stop) is None


def test_output_overload_and_underflow():
    playback = Playback()
    for _ in range(9):
        playback.send(tone(16))
    assert playback.skips == 2
    data = np.ones((256, 1), "i")
    playback.callback(data, len(data), None, SimpleNamespace(output_underflow=False))
    assert playback.waiting and not data[-1].any()
    assert playback.skips == 3


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_wave_render_preserves_tail_and_source(tmp_path, rate):
    source = tmp_path / "input.wav"
    dest = tmp_path / "out.wav"
    values = tone(rate + 97)
    with wave.open(str(source), "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes((values * 32767).astype("<i2").tobytes())
    with wave_pair(source, dest) as (src, sink):
        processor = Isolation(None, None, rate, rate)
        render(src, sink, processor, round(0.048 * rate))
    with wave.open(str(dest), "rb") as wav:
        assert wav.getnframes() == len(values)
        out = np.frombuffer(wav.readframes(len(values)), dtype="<i2") / 32768
    assert np.corrcoef(values, out)[0, 1] > 0.99
    with pytest.raises(FileExistsError), wave_pair(source, dest):
        pytest.fail("overwrote destination")


def test_check_output_only_with_fake_device(monkeypatch):
    from unittest.mock import MagicMock

    output = Mock(return_value=MagicMock(active=True))
    monkeypatch.setattr(
        worker, "devices", lambda: SimpleNamespace(destination=lambda name: (42, 44100, 1, True))
    )
    monkeypatch.setattr(
        worker, "sd", SimpleNamespace(OutputStream=output, WasapiSettings=lambda **kw: kw)
    )
    events = []
    worker.run(
        SimpleNamespace(wait=lambda _: False), events.append, True, "", "", "steam", None, None
    )
    assert "Микрофон не включался" in events[-1]
    assert output.call_args.kwargs["device"] == 42


def test_session_uses_spawn_without_starting_hardware():
    controller = Controller()
    assert controller.context.get_start_method() == "spawn"
    fake = Mock()
    controller.context = fake
    session = controller.start(False, "test", "usb", "out", False, True, None, None, None)
    fake.Process.return_value.start.assert_called_once()
    assert session.buffer is fake.RawArray.return_value
    fake.Process.return_value.start.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        controller.start(False, "", "", "", False, False, None, None, None)
    fake.Queue.return_value.close.assert_called_once()


@pytest.mark.integration
@pytest.mark.parametrize("backend", [CpuModel, GpuModel])
def test_real_onnx_inference(backend):
    if backend is GpuModel:
        import os

        if os.getenv("VINS_AUDIO_TEST_GPU") != "1":
            pytest.skip("Set VINS_AUDIO_TEST_GPU=1 for DirectML hardware tests")
    model = backend(MODEL_DIR)
    processor = Isolation(model, tone(48000), 48000, 48000)
    size = 1536 if backend is GpuModel else 2304
    first = processor.process(tone(size))
    assert first is not None and np.isfinite(first).all()
    processor.reset()
    np.testing.assert_allclose(processor.process(tone(size)), first, atol=1e-5)
    assert np.isfinite(processor.finish()).all()
    processor.close()
