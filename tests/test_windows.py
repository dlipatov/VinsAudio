"""Offline checks for startup and tray behavior. No device or live app interaction."""

import tkinter as tk
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest

from vins_audio.audio import worker
from vins_audio.profiles.storage import SIZE, Profiles
from vins_audio.ui import window as desktop
from vins_audio.windows import tray


def test_second_launch_signals_owner_only_when_interactive(monkeypatch):
    create = tray.create_event
    name = "Local\\VinsTest." + uuid.uuid4().hex
    monkeypatch.setattr(tray, "create_event", lambda a, b, c, _: create(a, b, c, name))
    instances = []
    try:
        owner = tray.SingleInstance(False)
        instances.append(owner)
        assert owner.owner
        other = tray.SingleInstance(True)
        instances.append(other)
        assert not other.owner and not owner.requested()
        other = tray.SingleInstance(False)
        instances.append(other)
        assert not other.owner and owner.requested()
        assert not owner.requested()
    finally:
        for item in instances:
            item.close()


def test_tray_actions_and_explorer_restart(monkeypatch):
    notify = Mock(return_value=True)
    monkeypatch.setattr(tray, "notify", notify)
    commands = []
    icon = tray.Tray(commands.append)
    try:
        assert icon.visible
        icon.update("active", "working", True)
        icon.dispatch(icon.hwnd, tray.WM_TRAY, 0, 0x202)
        icon.dispatch(icon.hwnd, icon.recreated, 0, 0)
        assert notify.call_args.args[0] == 0
        icon.dispatch(icon.hwnd, 0x10, 0, 0)
        assert commands == ["show", "exit"]
    finally:
        icon.close()
    assert not icon.visible


def test_background_selects_saved_profile_without_capture(monkeypatch, tmp_path):
    store = Profiles(tmp_path)
    name = store.save("Test", np.sin(np.arange(SIZE) * 0.1).astype("f") * 0.1)
    store.select("USB", "Steam", name)
    monkeypatch.setattr(desktop, "profiles", store)
    monkeypatch.setattr(
        desktop, "devices", lambda: SimpleNamespace(mics={"USB": 0}, routes={"Steam": 1})
    )
    mock = Mock()
    session = mock.return_value
    session.process.is_alive.return_value = True
    import queue

    session.events.get_nowait.side_effect = queue.Empty
    monkeypatch.setattr(desktop.Controller, "start", mock)
    shell = Mock(visible=True)
    win = tk.Tk()
    win.withdraw()
    monkeypatch.setattr(tk, "Tk", lambda: win)
    monkeypatch.setattr(win, "mainloop", lambda: None)
    try:
        desktop.window(True, SimpleNamespace(requested=lambda: False), lambda action: shell)
        assert mock.call_args.args[:6] == (False, name, "USB", "Steam", False, False)
        session.stop.set.assert_called_once()
        shell.close.assert_called_once()
    finally:
        win.destroy()


def test_device_loss_stops_stream(monkeypatch):
    source = MagicMock()
    source.__enter__.return_value.active = False
    monkeypatch.setattr(worker, "sd", SimpleNamespace(InputStream=lambda **kwargs: source))
    monkeypatch.setattr(
        worker, "mp", SimpleNamespace(parent_process=lambda: SimpleNamespace(is_alive=lambda: True))
    )
    stop = SimpleNamespace(is_set=lambda: False)
    with pytest.raises(RuntimeError, match="Потеряно аудиоустройство"):
        worker.process_mic(
            stop,
            Mock(),
            SimpleNamespace(mode=SimpleNamespace(value=1)),
            None,
            {"default_samplerate": 48000, "index": 1, "max_input_channels": 1},
            44100,
            None,
            None,
        )
    source.__exit__.assert_called_once()
