"""Local voice profiles and WASAPI device pairs. No device indices on disk."""

import re
import wave
from pathlib import Path

import numpy as np
import soxr

from vins_audio.config.settings import read_settings, write_settings

STEREO_PROFILE = "original.wav"

RATE = 16000
SIZE = 5 * RATE


def validate(samples):
    if not np.all(np.isfinite(samples)) or np.mean(samples**2) < 1e-6:
        raise ValueError("Слишком тихо. Проверь уровень микрофона и повтори запись.")
    if np.mean(np.abs(samples) >= 0.999) > 0.01:
        raise ValueError("Перегрузка. Уменьши уровень микрофона и повтори запись.")


def sample_name(name):
    name = name.strip()
    if not re.fullmatch(r"[\w ()-]{1,60}", name) or re.fullmatch(
        r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]", name, re.I
    ):
        raise ValueError(
            "Для имени используй буквы, цифры, пробелы, скобки и дефис. До 60 символов."
        )
    return name + ".wav"


class Profiles:
    def __init__(self, root):
        self.root = Path(root)
        self.folder = self.root / "profiles"
        self.config = self.root / "settings.json"

    def choices(self):
        names = {}
        if (self.root / STEREO_PROFILE).is_file() and not (self.root / STEREO_PROFILE).is_symlink():
            names[STEREO_PROFILE] = "Исходная стереозапись"
        for path in sorted(self.folder.glob("*.wav")):
            if path.name != STEREO_PROFILE and path.is_file() and not path.is_symlink():
                names[path.name] = path.stem
        return names

    def load(self):
        return read_settings(self.config)

    def select(self, mic, output, profile, auto_level=None, noise=None, intensity=75, volume=None):
        self.folder.mkdir(exist_ok=True, parents=True)
        data = dict(mic=mic, output=output, profile=profile)
        if auto_level is not None:
            data["auto_level"] = "on" if auto_level else "off"
        if noise is not None:
            data["noise"] = "on" if noise else "off"
            data["intensity"] = str(max(1, min(100, int(intensity))))
        if volume is not None:
            data["volume"] = str(max(0, min(200, int(volume))))
        write_settings(self.config, data)

    def save(self, name, samples):
        filename = sample_name(name)
        if filename.casefold() == STEREO_PROFILE:
            raise ValueError("Выбери другое имя образца.")
        if samples.shape != (SIZE,):
            raise ValueError("Для образца нужны пять секунд записи.")
        validate(samples)
        self.folder.mkdir(exist_ok=True, parents=True)
        path = self.folder / filename
        try:
            stream = path.open("xb")
        except FileExistsError:
            raise ValueError("Такой образец уже есть. Укажи другое имя.") from None
        try:
            with stream, wave.open(stream, "wb") as wav:
                wav.setparams((1, 2, RATE, SIZE, "NONE", ""))
                wav.writeframes(np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return filename

    def read(self, filename):
        if filename not in self.choices():
            raise ValueError("Образец недоступен. Выбери другой или запиши новый.")
        if filename == STEREO_PROFILE:
            # Read three seconds of the first channel, skipping the initial 1.05 s.
            with wave.open(str(self.root / STEREO_PROFILE), "rb") as wav:
                if wav.getparams()[:3] != (2, 4, 48000):
                    raise ValueError("Неверный формат исходной записи.")
                wav.setpos(50400)
                raw = np.frombuffer(wav.readframes(144000), dtype="<i4")
            if len(raw) != 288000:
                raise ValueError("Исходная запись слишком короткая.")
            return soxr.resample(raw[::2].astype(np.float32) / 2147483648, 48000, RATE)
        with wave.open(str(self.folder / filename), "rb") as wav:
            if wav.getparams()[:4] != (1, 2, RATE, SIZE):
                raise ValueError("Нужен образец из приложения. Запиши его заново.")
            samples = np.frombuffer(wav.readframes(SIZE), dtype="<i2").astype(np.float32) / 32768
        if samples.size != SIZE:
            raise ValueError("Неполная запись. Повтори запись.")
        validate(samples)
        return samples
