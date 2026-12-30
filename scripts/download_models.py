"""Download pinned ONNX models atomically. No network access with --verify."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

MODELS = Path(__file__).resolve().parents[1] / "models"


def matches(path: Path, meta: dict) -> bool:
    if not path.is_file() or path.stat().st_size != meta["size"]:
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == meta["sha256"]


def ensure(directory: Path, name: str, meta: dict, verify_only: bool) -> None:
    if Path(name).name != name or not name.endswith(".onnx"):
        raise ValueError("Invalid asset name")
    path = directory / name
    url = meta["url"]
    if not url.startswith("https://huggingface.co/") or f"/resolve/{meta['revision']}/" not in url:
        raise ValueError("Expected a pinned Hugging Face URL")
    fetch(path, meta, verify_only)


def fetch(path: Path, meta: dict, verify_only: bool) -> None:
    if matches(path, meta):
        return
    if verify_only:
        raise ValueError(f"Missing or invalid asset: {path.name}")
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        with urlopen(meta["url"], timeout=90) as response, pending.open("wb") as target:
            while chunk := response.read(1024 * 1024):
                if target.write(chunk) and target.tell() > meta["size"]:
                    raise ValueError("Download exceeded the expected asset size")
        if not matches(pending, meta):
            raise ValueError(f"SHA-256 mismatch: {path.name}")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    for name, meta in json.loads((MODELS / "manifest.json").read_text(encoding="utf-8")).items():
        ensure(MODELS, name, meta, args.verify)
        print(f"Verified {name}")


if __name__ == "__main__":
    main()
