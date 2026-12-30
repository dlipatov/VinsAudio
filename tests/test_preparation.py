import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest

from vins_audio.application import controller, prepare
from vins_audio.application.recovery import Streaming
from vins_audio.audio import worker
from vins_audio.audio.capture import Capture
from vins_audio.audio.playback import Output


def owner(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(controller, "time", SimpleNamespace(monotonic=lambda: clock.now))
    instance = controller.Controller()
    ctx = MagicMock()
    ctx.Process.return_value.is_alive.return_value = True
    reader, writer = MagicMock(), MagicMock()
    ctx.Pipe.return_value = reader, writer
    instance.context = ctx
    return instance, clock, reader, writer


def test_standby_defers_profile_and_route_selection_until_start(monkeypatch):
    instance, _, reader, writer = owner(monkeypatch)
    controls = (object(), object(), object())
    instance.prepare(48000, *controls)
    worker_session = instance.pending.session
    reader.close.assert_called_once()
    instance.prepare(48000, *controls)
    instance.context.Process.assert_called_once()
    writer.send.assert_not_called()
    ids = ("new microphone", "new virtual endpoint", "new output")
    session = instance.start(False, "second.wav", "USB", "Steam", False, False, *controls, ids)
    assert session is worker_session
    writer.send.assert_called_once_with(("second.wav", "USB", "Steam", ids))
    writer.close.assert_called_once()
    assert instance.pending is None
    instance.discard()
    session.stop.set.assert_not_called()
    session.process.terminate.assert_not_called()


@pytest.mark.parametrize(
    "check,profile,bypass,record,changed",
    [
        (True, "p", False, False, False),
        (False, "", False, False, False),
        (False, "p", True, False, False),
        (False, "p", False, True, False),
        (False, "p", False, False, True),
    ],
)
def test_incompatible_requests_do_not_activate_standby(
    monkeypatch, check, profile, bypass, record, changed
):
    instance, _, _, writer = owner(monkeypatch)
    instance.prepare(48000, None, None, None)
    instance.start(
        check, profile, "mic", "out", bypass, record, None, object() if changed else None, None
    )
    writer.send.assert_not_called()
    writer.close.assert_called_once()
    assert instance.pending is None
    assert instance.context.Process.call_args.kwargs["target"] is controller.audio_worker


def test_expiration_and_cancellation_release_resources_without_activation(monkeypatch):
    instance, clock, _, writer = owner(monkeypatch)
    instance.prepare(48000, None, None, None)
    session = instance.pending.session
    clock.now = 14
    instance.expire()
    session.stop.set.assert_not_called()
    clock.now = 15
    instance.expire()
    instance.discard()
    assert instance.pending is None
    session.stop.set.assert_called_once()
    writer.send.assert_not_called()
    writer.close.assert_called_once()
    session.process.terminate.assert_called_once()
    session.process.close.assert_called_once()
    session.events.close.assert_called_once()


def test_broken_activation_pipe_falls_back_to_normal_start(monkeypatch):
    instance, _, _, writer = owner(monkeypatch)
    instance.prepare(48000, None, None, None)
    writer.send.side_effect = BrokenPipeError()
    instance.start(False, "p", "mic", "out", False, False, None, None, None)
    writer.close.assert_called_once()
    assert instance.pending is None
    assert instance.context.Process.call_args.kwargs["target"] is controller.audio_worker


@pytest.mark.parametrize("event", ["cancel", "parent_exit", "closed", "stopped", "failed", "ok"])
def test_no_portaudio_before_activation_and_no_capture_after_cancellation(monkeypatch, event):
    loaded, ready, stop = threading.Event(), threading.Event(), threading.Event()
    reader = MagicMock()
    model = object()

    def build(rate):
        assert rate == 48000
        loaded.set()
        if event == "failed":
            raise RuntimeError("model error")
        return model

    def request():
        assert loaded.wait(2)
        if event == "closed":
            raise EOFError
        if event == "cancel":
            stop.set()
        return ("selected.wav", "mic", "out", None)

    active = Mock()

    def activate():
        if event == "stopped":
            stop.set()
        return active

    get_worker = Mock(side_effect=activate)
    parent = SimpleNamespace(is_alive=lambda: event != "parent_exit")
    monkeypatch.setattr(prepare.mp, "parent_process", lambda: parent)
    monkeypatch.setattr(prepare, "build_model", build)
    monkeypatch.setattr(prepare, "get_worker", get_worker)
    reader.recv.side_effect = request
    prepare.standby_worker(reader, stop, None, None, (None, None, None), 48000, ready)
    assert ready.is_set()
    if event in {"cancel", "parent_exit", "closed"}:
        get_worker.assert_not_called()
    if event in {"failed", "ok"}:
        active.assert_called_once()
        assert active.call_args.args[3:6] == ("selected.wav", "mic", "out")
        assert active.call_args.kwargs["preloaded"] is (model if event == "ok" else None)
    else:
        active.assert_not_called()


def test_silent_preparation_waits_for_playback_and_preserves_first_live_block(monkeypatch):
    stop = threading.Event()
    mode = SimpleNamespace(value=0)
    output = Output(mode)
    output.silent_start = True
    block = worker.MSEC * 48
    status = SimpleNamespace(input_overflow=False, output_underflow=False)
    processed, emitted, ready_at = [], [], []

    class Engine:
        def __init__(self, model, profile, *args):
            assert model is cached
            assert profile is selected

        def process(self, data):
            processed.append(data.copy())
            return data.copy()

    def advance(capture, cancel):
        if len(processed) >= 10:
            stop.set()
            return
        out = np.zeros((block, 1), dtype="i")
        output.callback(out, block, None, status)
        emitted.append(out.copy())
        # A nonzero source is present throughout warm-up. Only its first
        # block after the ready signal may enter the model and the output.
        value = 0.125 if not ready_at else 0.25
        capture.callback(np.full((block, 1), value, dtype="f"), block, None, status)

    def update(message):
        if isinstance(message, Streaming):
            assert output.current[1].started and not output.current[1].waiting
            ready_at.append(len(processed))

    cached, selected = object(), object()
    source = MagicMock()
    source.__enter__.return_value.active = True
    monkeypatch.setattr(worker.sd, "InputStream", lambda **kwargs: source)
    monkeypatch.setattr(Capture, "limit_delay", advance)
    monkeypatch.setattr(worker, "Isolation", Engine)
    monkeypatch.setattr(worker.profiles, "read", lambda name: selected)
    monkeypatch.setattr(worker.mp, "parent_process", lambda: SimpleNamespace(is_alive=lambda: True))
    worker.process_mic(
        stop,
        update,
        output,
        SimpleNamespace(active=True),
        dict(default_samplerate=48000, index=2, max_input_channels=1),
        48000,
        "new.wav",
        None,
        preloaded=cached,
    )
    assert ready_at == [4]
    assert not np.any(processed[:4])
    assert np.all(np.array(processed[4:]) == 0.25)
    assert not np.any(emitted[:7])
    assert np.all(np.array(emitted[7:]) > 0)
