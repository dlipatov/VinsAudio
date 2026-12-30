"""Import voice samples and settings only from the directory chosen by the user."""

import re
import shutil
from pathlib import Path

from vins_audio.profiles.storage import STEREO_PROFILE, Profiles, sample_name

from .settings import read_settings, write_settings


def migrate(source: Path, destination: Path) -> int:
    samples = source / "Samples"
    if not samples.is_dir() or samples.is_symlink() or samples.is_junction():
        raise ValueError("Выбери папку, содержащую каталог Samples.")
    store = Profiles(destination)
    settings = read_settings(samples / "settings.json")
    store.folder.mkdir(parents=True, exist_ok=True)
    count = 0
    selected = settings.get("profile", "")
    candidates = [
        f
        for f in source.glob("USB-*.wav")
        if re.fullmatch(r"USB-\d{8}-\d{6}\.wav", f.name) and not f.is_symlink()
    ]
    stereo = next((f for f in candidates if f.name == selected), None)
    if stereo is None and len(candidates) == 1:
        stereo = candidates[0]
    copies = {}
    if stereo is not None:
        copies[stereo] = store.root / STEREO_PROFILE
        if selected == stereo.name:
            settings["profile"] = STEREO_PROFILE
    for file in samples.glob("*.wav"):
        if not file.is_file() or file.is_symlink():
            continue
        name = sample_name(file.stem)
        if name.casefold() == STEREO_PROFILE:
            name = "original (imported).wav"
            suffix = 2
            while (samples / name).exists():
                name = f"original (imported {suffix}).wav"
                suffix += 1
            if selected == file.name:
                settings["profile"] = name
        copies[file] = store.folder / name
    for old, new in copies.items():
        try:
            stream = new.open("xb")
        except FileExistsError:
            continue
        try:
            with stream, old.open("rb") as src:
                shutil.copyfileobj(src, stream)
        except Exception:
            new.unlink(missing_ok=True)
            raise
        count += 1
    if settings and not store.config.exists():
        write_settings(store.config, settings)
    return count
