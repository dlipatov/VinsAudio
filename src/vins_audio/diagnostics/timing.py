"""Optional block traces for explicit bench runs. Never serialize audio or profiles."""

import json
import queue
import threading
import time
from pathlib import Path


class Timing:
    def __init__(self, path: Path) -> None:
        self.start = self.last = time.perf_counter()
        self.marks: dict[str, float] = {}
        self.rows: queue.Queue[dict | None] = queue.Queue(maxsize=512)
        self.lost = 0
        self.error: OSError | None = None
        self.file = path.open("x", encoding="utf-8")
        self.thread = threading.Thread(target=self._write, daemon=True)
        self.thread.start()

    def _write(self) -> None:
        try:
            with self.file:
                while (row := self.rows.get()) is not None:
                    self.file.write(json.dumps(row, separators=(",", ":")) + "\n")
                    if self.rows.empty():
                        self.file.flush()
        except OSError as exc:
            self.error = exc

    def begin(self) -> None:
        self.marks = {}
        self.last = time.perf_counter()

    def mark(self, stage: str) -> None:
        now = time.perf_counter()
        self.marks[stage] = round(1000 * (now - self.last), 4)
        self.last = now

    def emit(self, **fields) -> None:
        row = dict(t=round(time.perf_counter() - self.start, 6), **fields)
        try:
            self.rows.put_nowait(row)
        except queue.Full:
            self.lost += 1

    def block(
        self,
        capture,
        output,
        play,
        out_rate: int,
        generation: int,
        backend: str,
        trim_ppm: float | None = None,
    ) -> None:
        self.emit(
            generation=generation,
            backend=backend,
            trim_ppm=trim_ppm,
            route="WDM-KS" if output.ks else "WASAPI",
            ms=self.marks,
            input_ms=1000 * (capture.frames_in - capture.frames_out) / capture.rate,
            output_ms=1000 * play.queued_frames / out_rate,
            input_overflow=capture.overflows,
            input_full=capture.dropped - capture.backlog_resets,
            backlog_resets=capture.backlog_resets,
            discarded_frames=capture.discarded_frames,
            evictions=output.evictions + play.evictions,
            starvations=output.starvations + play.skips - play.evictions,
            driver=output.driver_skips + play.driver_skips,
            flushes=output.flushes,
        )

    def close(self) -> None:
        while self.thread.is_alive():
            try:
                self.rows.put(None, timeout=0.1)
                break
            except queue.Full:
                continue
        self.thread.join()
        if self.error:
            raise self.error
        if self.lost:
            raise RuntimeError(f"Trace incomplete: {self.lost} dropped rows")
