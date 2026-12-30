"""Deterministic offline block driver. No access to PortAudio or live devices."""

import wave
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from vins_audio.processing.interfaces import AudioBlock, AudioProcessor, AudioSink, AudioSource


class WaveSource:
    def __init__(self, wav: wave.Wave_read):
        self.wav = wav
        self.rate = wav.getframerate()
        if wav.getsampwidth() != 2 or wav.getnchannels() not in (1, 2):
            raise ValueError("Expected mono or stereo PCM16 WAV")

    def read(self, count: int) -> AudioBlock:
        data = np.frombuffer(self.wav.readframes(count), dtype="<i2")
        return data[:: self.wav.getnchannels()].astype("f") / 32768.0


class WaveSink:
    def __init__(self, wav: wave.Wave_write, rate: int):
        self.wav = wav
        wav.setparams((1, 2, rate, 0, "NONE", ""))

    def send(self, audio: AudioBlock) -> None:
        self.wav.writeframesraw(np.rint(np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


@contextmanager
def wave_pair(source: Path, destination: Path):
    with wave.open(str(source), "rb") as reader:
        src = WaveSource(reader)
        with destination.open("xb") as file, wave.open(file, "wb") as writer:
            yield src, WaveSink(writer, src.rate)


def render(
    source: AudioSource,
    sink: AudioSink,
    processor: AudioProcessor,
    block: int,
    first_extra: int = 0,
) -> None:
    """Deliver full blocks, zero-pad one short read and trim startup and tail latency."""
    if block <= 0 or first_extra < 0:
        raise ValueError("Invalid block length")
    size = block + first_extra
    remaining = 0
    skip = round(processor.latency_ms * source.rate / 1000)

    def send(audio):
        nonlocal remaining, skip
        if audio is None:
            return
        drop = min(len(audio), skip)
        skip -= drop
        out = audio[drop : drop + remaining]
        if len(out):
            sink.send(out)
            remaining -= len(out)

    try:
        while True:
            chunk = source.read(size)
            if not len(chunk):
                break
            remaining += len(chunk)
            if len(chunk) < size:
                chunk = np.pad(chunk, (0, size - len(chunk)))
            send(processor.process(chunk))
            size = block
        if remaining:
            send(processor.finish())
        if remaining:
            raise RuntimeError("Audio processor did not flush pending samples")
    finally:
        processor.close()
