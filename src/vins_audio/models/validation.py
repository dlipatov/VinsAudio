"""Verify local model assets without contacting the network."""

import hashlib
import json
from pathlib import Path

from vins_audio.config.paths import MODEL_DIR


def manifest(directory: Path = MODEL_DIR) -> dict:
    return json.loads((directory / "manifest.json").read_text(encoding="utf-8"))


def verify(directory: Path, name: str) -> Path:
    spec = manifest(directory)[name]
    path = directory / name
    if not path.is_file() or path.stat().st_size != spec["size"]:
        raise ValueError(f"Файл модели отсутствует или повреждён: {name}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != spec["sha256"]:
            raise ValueError(f"Не совпадает SHA-256 модели {name}")
    return path
