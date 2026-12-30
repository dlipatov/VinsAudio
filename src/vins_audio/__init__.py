"""Offline microphone processing for Windows."""

import re

# Calendar release identifier shared by Python and the Windows packages.
RELEASE = "2026-12-01"


def package_version(label: str) -> str:
    """Map YYYY-MM-NN to the numeric Python and Windows release components."""
    if not re.fullmatch(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])-(0[1-9]|[1-9][0-9]+)", label):
        raise ValueError(f"Invalid release label: {label}")
    year, month, number = map(int, label.split("-"))
    if number > 65535:
        raise ValueError("Release number exceeds the Windows version field")
    return f"{year}.{month}.{number}"


__version__ = package_version(RELEASE)
