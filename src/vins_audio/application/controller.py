"""Own the process boundary. Pass shared controls, never GUI objects, to children."""

import multiprocessing as mp
import time
from dataclasses import dataclass
from typing import Any

from vins_audio.application.prepare import standby_worker
from vins_audio.audio.worker import audio_worker
from vins_audio.profiles.storage import SIZE


@dataclass
class Session:
    process: Any
    stop: Any
    events: Any
    mode: Any
    buffer: Any


@dataclass
class Preparation:
    session: Session
    writer: Any
    ready: Any
    controls: tuple
    rate: int
    expires: float


class Controller:
    def __init__(self):
        self.context = mp.get_context("spawn")
        self.pending: Preparation | None = None

    def prepare(self, rate, auto_level, strength, volume):
        """One short-lived worker. Do not retain profile or endpoint selections."""
        controls = (auto_level, strength, volume)
        self.expire()
        if self.pending is not None:
            if self.pending.rate == rate and self.pending.controls == controls:
                return
            self.discard()
        ctx = self.context
        stop, ready = ctx.Event(), ctx.Event()
        mode = ctx.RawValue("I", 0)
        events = ctx.Queue()
        reader, writer = ctx.Pipe(duplex=False)
        try:
            process = ctx.Process(
                target=standby_worker,
                args=(reader, stop, events, mode, controls, rate, ready),
                daemon=True,
            )
            process.start()
        except Exception:
            writer.close()
            events.close()
            raise
        finally:
            reader.close()
        self.pending = Preparation(
            Session(process, stop, events, mode, None),
            writer,
            ready,
            controls,
            rate,
            time.monotonic() + 15,
        )

    def expire(self):
        if self.pending is not None and (
            time.monotonic() >= self.pending.expires or not self.pending.session.process.is_alive()
        ):
            self.discard()

    def discard(self):
        pending, self.pending = self.pending, None
        if pending is None:
            return
        session = pending.session
        session.stop.set()
        pending.writer.close()
        process = session.process
        process.join(0.1)
        if process.is_alive():
            # The unopened worker owns no audio streams or user files. None
            # of its private communication objects are reused after this.
            process.terminate()
            process.join()
        process.close()
        session.events.close()

    def start(
        self,
        check_only,
        profile,
        mic,
        target,
        bypass,
        recording,
        auto_level,
        strength,
        volume,
        expected=None,
    ) -> Session:
        self.expire()
        pending = self.pending
        if pending is not None:
            if (
                profile
                and not (bypass or recording or check_only)
                and pending.controls == (auto_level, strength, volume)
            ):
                try:
                    pending.writer.send((profile, mic, target, expected))
                except (OSError, EOFError):
                    self.discard()
                else:
                    pending.writer.close()
                    self.pending = None
                    return pending.session
            else:
                self.discard()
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
                    expected,
                ),
                daemon=True,
            )
            process.start()
        except Exception:
            events.close()
            raise
        return Session(process, stop, events, mode, buffer)
