"""Own the process boundary. Pass shared controls, never GUI objects, to children."""

import multiprocessing as mp
from dataclasses import dataclass
from typing import Any

from vins_audio.audio.worker import audio_worker
from vins_audio.profiles.storage import SIZE


@dataclass
class Session:
    process: Any
    stop: Any
    events: Any
    mode: Any
    buffer: Any


class Controller:
    def __init__(self):
        self.context = mp.get_context("spawn")

    def start(
        self, check_only, profile, mic, target, bypass, recording, auto_level, strength, volume
    ) -> Session:
        ctx = self.context
        stop = ctx.Event()
        mode = ctx.RawValue("I", int(bypass))
        buffer = ctx.RawArray("f", SIZE) if recording else None
        events = ctx.Queue()
        try:
            process = ctx.Process(
                target=audio_worker,
                args=(
                    stop,
                    events,
                    check_only,
                    profile,
                    mic,
                    target,
                    mode,
                    buffer,
                    auto_level,
                    strength,
                    volume,
                ),
                daemon=True,
            )
            process.start()
        except Exception:
            events.close()
            raise
        return Session(process, stop, events, mode, buffer)
