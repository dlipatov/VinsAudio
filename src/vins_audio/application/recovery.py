"""Retry only the selected filtered route. No microphone or GUI access."""

from dataclasses import dataclass

Route = tuple[str, str, str]
DELAYS = (3, 5, 10, 15, 20)


@dataclass(frozen=True)
class RouteReady:
    route: Route | None


@dataclass(frozen=True)
class Interrupted:
    message: str


@dataclass(frozen=True)
class Streaming:
    generation: int
    message: str


@dataclass
class Recovery:
    route: Route | None = None
    attempts: int = 0
    streaming_since: float | None = None

    def streaming(self, now: float) -> None:
        if self.streaming_since is None:
            self.streaming_since = now
        elif now - self.streaming_since >= 30:
            self.attempts = 0

    def retry(self, *, startup: bool, eligible: bool) -> int | None:
        self.streaming_since = None
        if not eligible or (not startup and self.route is None) or self.attempts >= len(DELAYS):
            return None
        delay = DELAYS[self.attempts]
        self.attempts += 1
        return delay
