"""Atomic settings storage with support for flat and schema-tagged JSON."""

import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile


@dataclass(frozen=True)
class Settings:
    mic: str = ""
    output: str = ""
    profile: str = ""
    auto_level: str = "on"
    noise: str = "off"
    intensity: str = "75"
    volume: str = "80"

    @classmethod
    def parse(cls, data: dict[str, str]) -> "Settings":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


def read_settings(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and "schema" in data:
        if data["schema"] != 1:
            raise ValueError("Неподдерживаемая версия настроек.")
        data = data.get("settings")
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("Повреждены настройки settings.json.")
    return {k: v for k, v in data.items() if k in Settings.__dataclass_fields__}


def write_settings(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"schema": 1, "settings": values}, ensure_ascii=False, indent=2)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        pending.write_text(data, encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
