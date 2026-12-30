"""Streaming contracts. Each chunk contains normalized mono float32 samples."""

from typing import Protocol

import numpy as np
from numpy.typing import NDArray

type AudioBlock = NDArray[np.float32]


class AudioProcessor(Protocol):
    def process(self, src: AudioBlock) -> AudioBlock | None: ...
    def finish(self) -> AudioBlock: ...
    def reset(self) -> None: ...
    def close(self) -> None: ...
    @property
    def latency_ms(self) -> float: ...


class AudioSource(Protocol):
    rate: int

    def read(self, count: int) -> AudioBlock: ...


class AudioSink(Protocol):
    def send(self, audio: AudioBlock) -> None: ...
