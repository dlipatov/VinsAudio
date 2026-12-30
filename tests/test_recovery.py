"""Audio failures and recovery without opening any hardware."""

import json
import queue
import threading
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from vins_audio.application.recovery import Interrupted, Recovery, RouteReady, Streaming
from vins_audio.audio import health, worker
from vins_audio.audio.capture import Capture
from vins_audio.audio.devices import STEAM, Devices, MissingDevice
from vins_audio.audio.pipeline import Isolation
from vins_audio.audio.playback import Output
from vins_audio.diagnostics.timing import Timing
from vins_audio.models.cpu import cpu_threads
from vins_audio.profiles.storage import SIZE, Profiles
from vins_audio.ui import window as desktop


@pytest.mark.parametrize(
    ("setting", "expected"),
    [("", 5), ("6", 6), ("1", 1), ("8", 8), ("0", 5), ("9", 5), ("unknown", 5)],
)
def test_cpu_thread_override(monkeypatch, setting, expected):
    monkeypatch.setenv("VINS_AUDIO_CPU_THREADS", setting)
    assert cpu_threads() == expected


@pytest.mark.parametrize("prepared,changed", [(False, False), (True, False), (True, True)])
def test_opening_packet_survives_startup_but_not_a_mode_change(monkeypatch, prepared, changed):
    stop = threading.Event()
    mode = SimpleNamespace(value=0)
    output = Output(mode)
    events, samples = [], []
    model = object()
    profile = np.zeros(48000, "f")
    status = SimpleNamespace(input_overflow=False)

    class Engine:
        def __init__(self, *args):
            events.append("isolation")

        def process(self, data):
            samples.append(data[0])
            return data

    def noise():
        events.append("noise")
        return None

    class Source:
        active = True

        def __init__(self, **options):
            events.append("open")
            self.input = options["callback"]

        def __enter__(self):
            self.input(np.full((480, 1), 0.125, "f"), 480, None, status)
            if changed:
                mode.value += 2
            return self

        def __exit__(self, *args):
            pass

    def feed(capture, cancel):
        size = worker.MSEC * 48
        capture.callback(np.full((size, 1), 0.25, "f"), size, None, status)

    def update(message):
        if isinstance(message, Streaming):
            stop.set()

    monkeypatch.setattr(worker, "Isolation", Engine)
    monkeypatch.setattr(worker, "load_model", lambda *args: model)
    monkeypatch.setattr(worker.profiles, "read", lambda _: profile)
    monkeypatch.setattr(worker.sd, "InputStream", Source)
    monkeypatch.setattr(worker.mp, "parent_process", lambda: SimpleNamespace(is_alive=lambda: True))
    monkeypatch.setattr(output.noise, "start", noise)
    monkeypatch.setattr(Capture, "limit_delay", feed)
    worker.process_mic(
        stop,
        update,
        output,
        SimpleNamespace(active=True),
        dict(default_samplerate=48000, index=2, max_input_channels=1),
        44100,
        "test",
        None,
        prepared=(model, profile, Engine()) if prepared else None,
    )
    assert events[:3] == ["isolation", "noise", "open"]
    assert events[3:] == (["isolation", "noise"] if changed else [])
    assert samples == [0.25 if changed else 0.125]


def test_ks_stall_does_not_add_three_blocks_of_permanent_delay():
    output = Output(SimpleNamespace(value=0))
    play = output.switch(0, fast=True)
    status = SimpleNamespace(output_underflow=False)
    pcm = np.empty((705, 1), "i")
    for _ in range(2):
        play.send(np.ones(1058, "f") * 0.1)
    for _ in range(4):
        play.callback(pcm, len(pcm), None, status)
    assert play.skips == 1 and play.waiting
    initial = np.full(1058, 0.125, dtype="f")
    play.send(initial)
    play.callback(pcm, len(pcm), None, status)
    assert not pcm.any()
    expected = list((initial * 2147483647).astype("i"))
    heard = []
    for i in range(30):
        # Two 24 ms blocks per three 16 ms callbacks after the missed deadline.
        if i % 3 != 2:
            samples = np.linspace(0.1, 0.5, 1058, dtype="f")
            play.send(samples)
            expected.extend((samples * 2147483647).astype("i"))
        play.callback(pcm, len(pcm), None, status)
        heard.extend(pcm[:, 0])
    assert play.skips == 1 and play.queued_frames == len(expected) - len(heard)
    np.testing.assert_array_equal(heard, expected[: len(heard)])


IDS = ("input", "virtual", "sink")


@pytest.mark.parametrize(
    ("code", "retry"), [(-9985, True), (-9996, True), (-9997, False), (-9998, False)]
)
def test_worker_distinguishes_disconnect_from_invalid_format(monkeypatch, code, retry):
    events = queue.Queue()
    monkeypatch.setattr(worker, "configure_logging", Mock())
    monkeypatch.setattr(worker, "run", Mock(side_effect=worker.sd.PortAudioError("test", code)))
    worker.audio_worker(None, events, False, "saved", "mic", "sink", None, None)
    assert isinstance(events.get_nowait(), Interrupted) is retry


def test_worker_never_restarts_failed_cpu_as_bypass(monkeypatch):
    events = queue.Queue()
    monkeypatch.setattr(worker, "configure_logging", Mock())
    run = Mock(side_effect=RuntimeError("CPU model failure"))
    monkeypatch.setattr(worker, "run", run)
    worker.audio_worker(None, events, False, "saved", "mic", "sink", None, None)
    run.assert_called_once()
    assert events.get_nowait().startswith("Остановлено.")


def test_output_switch_during_callback_discards_old_samples(monkeypatch):
    output = Output(SimpleNamespace(value=0))
    old = output.switch(0)

    def switch(data, frames, timing, status):
        data.fill(115)
        output.switch(0)

    monkeypatch.setattr(old, "callback", switch)
    data = np.ones((100, 1), "i")
    output.callback(data, len(data), None, None)
    assert not data.any()


def test_retry_limit_and_new_outage():
    policy = Recovery()
    assert policy.retry(startup=False, eligible=True) is None
    assert policy.retry(startup=True, eligible=False) is None
    policy.route = IDS
    for wait in [3, 5, 10, 15, 20, None]:
        policy.streaming(0)
        policy.streaming(29)
        assert policy.retry(startup=False, eligible=True) == wait
    policy.streaming(0)
    policy.streaming(30)
    assert policy.retry(startup=False, eligible=True) == 3


def test_watchdog_only_stops_stalled_sink(monkeypatch):
    now = [0]
    monkeypatch.setattr(health, "time", SimpleNamespace(monotonic=lambda: now[0]))
    guard = health.OutputWatchdog()
    for now[0] in (1, 2, 10):
        guard.check(now[0] * 100)
    now[0] += 1
    with pytest.raises(health.DeviceLost):
        guard.check(1000)


def test_starved_capture():
    capture = Capture(1000)
    capture.pending.get = Mock(side_effect=queue.Empty)
    with pytest.raises(health.DeviceLost):
        capture.read(100, threading.Event())


def test_route_reordering_missing_and_substitution(monkeypatch):
    def catalog(indices):
        items = [
            dict(
                index=i,
                name=name,
                hostapi=0,
                max_input_channels=int(n != 2),
                max_output_channels=int(n == 2),
                default_samplerate=44100,
            )
            for n, (i, name) in enumerate(zip(indices, ["USB", STEAM, STEAM, "USB"], strict=False))
        ]
        return Devices(items, [dict(name="Windows WASAPI")])

    monkeypatch.setattr(worker, "endpoint_id", lambda i: IDS[i % 3])
    for offset in (0, 3):
        devices = catalog(range(offset, offset + 3))
        assert worker.route_identity(devices, "USB", STEAM, offset + 2) == IDS
    with pytest.raises(ValueError, match="несколько"):
        catalog(range(4)).source("USB")
    with pytest.raises(MissingDevice):
        catalog(range(2)).destination(STEAM)
    monkeypatch.setattr(worker, "devices", lambda: devices)
    monkeypatch.setattr(worker, "sd", SimpleNamespace())
    for bad in [None, "other"]:
        monkeypatch.setattr(worker, "endpoint_id", lambda _, value=bad: value)
        with pytest.raises(ValueError, match="изменились"):
            worker.run(None, None, False, "p", "USB", STEAM, None, None, expected=IDS)


def test_trace_counts_partial_frames_and_discontinuities(tmp_path):
    capture = Capture(1000)
    capture.callback(np.zeros((510, 1)), 510, None, SimpleNamespace(input_overflow=True))
    capture.limit_delay(threading.Event())
    output = Output(SimpleNamespace(value=0))
    play = output.switch(0)
    for _ in range(8):
        play.send(np.ones(20))
    status = SimpleNamespace(output_underflow=False)
    output.callback(np.zeros((7, 1)), 7, None, status)
    assert play.queued_frames == 133
    status.output_underflow = True
    output.callback(np.zeros((200, 1)), 200, None, status)
    assert play.queued_frames == 0
    play = output.switch(0)
    path = tmp_path / "trace.jsonl"
    timing = Timing(path)
    try:
        engine = Isolation(None, None, 48000, 48000)
        engine.timing = timing
        timing.begin()
        engine.process(np.zeros(2304, "f"))
        timing.block(capture, output, play, 1000, 0, "test")
    finally:
        timing.close()
    row = json.loads(path.read_text())
    assert row["input_ms"] == 100 and row["discarded_frames"] == 410
    assert row["flushes"] == row["starvations"] == row["driver"] == row["evictions"] == 1
    assert row["input_overflow"] == row["backlog_resets"] == 1
    assert row["input_full"] == 0
    assert set(row["ms"]) == {"downsample", "isolation", "upsample"}
    with pytest.raises(FileExistsError):
        Timing(path)


@pytest.mark.parametrize(
    "event",
    [
        "retry",
        "cancel",
        "exit",
        "permanent",
        "hung",
        "unknown",
        "exhausted",
        "unavailable",
        "no_profile",
        "stale",
        "warmup_exit",
    ],
)
def test_restart_in_window(monkeypatch, tmp_path, event):
    store = Profiles(tmp_path)
    name = "" if event == "no_profile" else store.save("Test", np.full(SIZE, 0.1, "f"))
    store.select("USB", "Steam", name)
    monkeypatch.setattr(desktop, "profiles", store)
    monkeypatch.setattr(
        desktop, "devices", lambda: SimpleNamespace(mics={"USB": 0}, routes={"Steam": 1})
    )
    shell = Mock(visible=True)
    clock = [0]
    monkeypatch.setattr(desktop, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    session = Mock()
    session.events = queue.Queue()
    session.events.close = Mock()
    session.mode.value = 0
    if event not in {"unavailable", "warmup_exit"}:
        session.events.put(RouteReady(None if event == "unknown" else IDS))
        session.events.put(Streaming(1 if event == "stale" else 0, "Фильтр работает CPU"))
    session.process.is_alive.return_value = event in {"hung", "warmup_exit"}
    if event not in {"hung", "warmup_exit"}:
        session.events.put("Ошибка модели" if event == "permanent" else Interrupted("обрыв"))
    session.process.exitcode = 0
    start = Mock(return_value=session)
    monkeypatch.setattr(desktop.Controller, "start", start)
    win = tk.Tk()
    win.withdraw()
    monkeypatch.setattr(tk, "Tk", lambda: win)
    # Run only the application's polling callback, with a deterministic clock.
    pending = []
    real_after = win.after
    monkeypatch.setattr(
        win,
        "after",
        lambda ms, fn, *args: (
            pending.append(fn) if fn.__name__ == "poll" else real_after(ms, fn, *args)
        ),
    )
    actions = []

    def tray(action):
        actions.append(action)
        return shell

    def loop():
        if event == "no_profile":
            clock[0] = 100
            pending.pop()()
            start.assert_not_called()
            return
        if event == "warmup_exit":
            actions[0]("exit")
            pending.pop()()
            session.stop.set.assert_called_once()
            session.process.is_alive.return_value = False
            clock[0] = 2
            pending.pop()()
            session.process.join.assert_called_once()
            session.process.close.assert_called_once()
            session.events.close.assert_called_once()
            start.assert_called_once()
            return
        if event in {"exhausted", "unavailable"}:
            expected = None if event == "unavailable" else IDS
            for attempt, delay in enumerate((3, 5, 10, 15, 20), start=1):
                clock[0] += delay - 0.25
                pending.pop()()
                assert start.call_count == attempt
                assert session.process.close.call_count == attempt
                assert session.events.close.call_count == attempt
                session.events.put(Interrupted("ещё недоступно"))
                clock[0] += 0.25
                pending.pop()()
                assert start.call_count == attempt + 1
                assert start.call_args.args[-1] == expected
                assert start.call_args.args[:6] == (False, name, "USB", "Steam", False, False)
            clock[0] += 100
            pending.pop()()
            assert start.call_count == 6
            # A user request after the retry budget expires starts a new session.
            actions[0]("toggle")
            pending.pop()()
            assert start.call_count == 7
            assert start.call_args.args[-1] is None
            return
        if event in ("cancel", "exit", "hung"):
            actions[0]("exit" if event == "exit" else "toggle")
        clock[0] = 2
        pending.pop()()
        assert start.call_count == 1
        if event == "exit":
            return
        clock[0] = 7
        pending.pop()()
        if event in {"retry", "stale"}:
            assert start.call_count == 2
            assert start.call_args.args[-1] == IDS
            assert start.call_args.args[:6] == (False, name, "USB", "Steam", False, False)
            if event == "stale":
                assert all(call.args[0] != "active" for call in shell.update.call_args_list)
        else:
            assert start.call_count == 1
        if event == "hung":
            session.process.terminate.assert_called_once()

    monkeypatch.setattr(win, "mainloop", loop)
    try:
        desktop.window(True, SimpleNamespace(requested=lambda: False), tray)
    finally:
        if event not in {"exit", "warmup_exit"}:
            win.destroy()
