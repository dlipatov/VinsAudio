"""Offline comparisons. Default input is generated, no audio devices are opened."""

import argparse
import csv
import html
import json
import platform
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import soxr

from vins_audio.audio.file_io import WaveSource
from vins_audio.audio.pipeline import Isolation
from vins_audio.config.paths import MODEL_DIR
from vins_audio.models.cpu import CpuModel
from vins_audio.models.denoising import NoiseStage
from vins_audio.models.directml import GpuModel
from vins_audio.models.validation import manifest

RATE = 48000


def signal(rate, seconds):
    t = np.arange(rate * seconds) / rate
    phase = 2 * np.pi * (170 * t + 2 * np.sin(10 * t))
    x = sum(np.sin(i * phase) / i for i in range(1, 12)) * 0.1 * (0.6 + 0.4 * np.sin(23 * t))
    return x.astype("f")


def load(path):
    with wave.open(str(path), "rb") as wav:
        block = WaveSource(wav).read(wav.getnframes())
        return (
            soxr.resample(block, wav.getframerate(), RATE) if wav.getframerate() != RATE else block
        )


def db(energy):
    return float(10 * np.log10(max(float(energy), 1e-15)))


def score(reference, estimate):
    signal = reference.astype("d") - reference.mean()
    output = estimate.astype("d") - estimate.mean()
    if not signal.any() or not output.any():
        return None
    projection = signal * np.dot(output, signal) / np.dot(signal, signal)
    return db(np.sum(projection**2)) - db(np.sum((output - projection) ** 2))


def measure(model, ref, x, clean, strength, speech):
    gpu = isinstance(model, GpuModel)
    engine = Isolation(model, ref, RATE, RATE)
    if strength:
        stage = NoiseStage(MODEL_DIR, SimpleNamespace(value=strength))
        engine.noise = stage.start()
        if engine.noise is None:
            raise RuntimeError(stage.error)
    block = 1152 if gpu else 2304
    pos = 0
    elapsed = []
    blocks = []
    while pos < len(x):
        size = block + (384 if pos == 0 and gpu else 0)
        data = x[pos : pos + size]
        if len(data) < size:
            data = np.pad(data, (0, size - len(data)))
        start = time.perf_counter()
        out = engine.process(data)
        elapsed.append((time.perf_counter() - start) * 1000)
        if out is not None:
            blocks.append(out)
        pos += size
    tail = engine.finish()
    if strength and stage.error:
        raise RuntimeError(stage.error)
    trim = round(engine.latency_ms * RATE / 1000)
    y = np.concatenate([*blocks, tail])[trim : trim + len(x)]
    engine.close()
    if not np.isfinite(y).all() or len(y) != len(x):
        raise ValueError("Invalid output")
    times = np.array(elapsed[5:] or elapsed)
    p50, p95, p99 = np.percentile(times, [50, 95, 99])
    row = dict(
        provider="DirectML" if gpu else ("CPU" if model else "DPDFNet only"),
        noise_percent=strength,
        block_ms=block / 48,
        p50_ms=float(p50),
        p95_ms=float(p95),
        p99_ms=float(p99),
        rtf=float(times.mean() * 48 / block),
        peak=float(abs(y).max()),
        rms_dbfs=db(np.mean(y**2)),
        clipping=float(np.mean(abs(y) >= 1)),
    )
    if speech:
        from pystoi import stoi

        before = score(clean, x)
        after = score(clean, y)
        row.update(
            si_snr=after,
            si_snri=after - before if before is not None and after is not None else None,
            stoi=float(stoi(clean, y, RATE, extended=False)),
        )
    return {k: round(v, 5) if isinstance(v, float) else v for k, v in row.items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--seconds", type=int, default=3)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--interference", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "reports")
    args = parser.parse_args()
    speech = args.target is not None
    if any([speech, args.interference, args.reference]) and not all(
        [speech, args.interference, args.reference]
    ):
        parser.error("Use --target, --reference and --interference together")
    if args.seconds < 1:
        parser.error("Expected positive --seconds")
    if speech:
        clean = load(args.target)
        ref = soxr.resample(load(args.reference), RATE, 16000)
        if len(clean) < RATE or not np.any(clean):
            parser.error("Supply at least one second of target speech")
        noise = load(args.interference)
        if not len(noise):
            parser.error("Empty interference")
        mixture = clean + np.resize(noise, clean.shape)
    else:
        clean = signal(RATE, args.seconds)
        ref = signal(16000, 5)
        mixture = clean + np.random.RandomState(123).randn(len(clean)).astype("f") * 0.002
    rows = []
    for cls in [CpuModel, GpuModel] if args.gpu else [CpuModel]:
        model = cls(MODEL_DIR)
        for strength in [0, 50, 75, 100]:
            rows.append(measure(model, ref, mixture, clean, strength, speech))
    rows.append(measure(None, None, mixture, clean, 75, speech))
    args.out.mkdir(parents=True, exist_ok=True)
    metadata = {
        "input": "speech" if speech else "synthetic tones, seed 123",
        "seconds": len(clean) / RATE,
        "cpu": platform.processor(),
        "system": platform.platform(),
        "models": {k: v["sha256"] for k, v in manifest().items()},
        "results": rows,
    }
    (args.out / "metrics.json").write_text(
        json.dumps(metadata, indent=2, allow_nan=False), encoding="utf-8"
    )
    with (args.out / "comparison.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    def tr(values, tag):
        return "<tr>" + "".join(f"<{tag}>{html.escape(str(v))}</{tag}>" for v in values) + "</tr>"

    table = tr(rows[0].keys(), "th") + "".join(tr(row.values(), "td") for row in rows)
    page = """<!doctype html><meta charset="UTF-8"><title>VINS Engine</title>
    <style>body{font:16px system-ui;margin:4%;color:#182a3b}th,td{padding:9px;text-align:right}th{background:#007963;color:white}tr:nth-child(even){background:#edf7f4}</style>
    <h1>VINS Engine · Offline benchmark</h1><p>Block computation times only. Device latency is excluded.</p>"""
    (args.out / "summary.html").write_text(
        page + f"<p>{metadata['input']}</p><table>{table}</table>", encoding="utf8"
    )
    print(args.out / "summary.html")


if __name__ == "__main__":
    main()
