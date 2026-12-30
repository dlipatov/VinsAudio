"""Separate bundled, read-only models from writable per-user files."""

import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
BASE = Path(sys.executable).resolve().parents[1] if FROZEN else Path(__file__).resolve().parents[3]
PORTABLE = FROZEN and (BASE / "portable.flag").is_file()


def storage_paths(base: Path, portable: bool) -> tuple[Path, Path]:
    """Never use a host profile or external models in a portable distribution."""
    if portable:
        return base / "data", base / "models"
    data = os.environ.get("VINS_AUDIO_DATA")
    models = os.environ.get("VINS_AUDIO_MODELS")
    return (
        Path(data) if data else Path(os.environ["LOCALAPPDATA"]) / "VinsAudio",
        Path(models) if models else base / "models",
    )


DATA_DIR, MODEL_DIR = storage_paths(BASE, PORTABLE)


def flag(name: str) -> bool:
    return os.getenv("VINS_AUDIO_" + name, os.getenv("VOXLOCK_" + name)) == "1"
