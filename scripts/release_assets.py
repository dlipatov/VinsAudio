"""Stage only known assets. Reject source trees, profiles and stray models."""

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
from importlib.metadata import distribution
from pathlib import Path
from runpy import run_path
from zipfile import ZipFile

from download_models import fetch
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "build/standalone/VinsAudio"


SOURCE_MANIFEST = ROOT / "packaging/windows/sources.json"
NOTICES = {
    "Apache-2.0",
    "CPython-credits",
    "DirectML-LICENSE",
    "DirectML-LICENSE-CODE",
    "DirectML-ThirdPartyNotices",
    "Expat",
    "PortAudio",
    "Tcl",
    "libffi",
    "mpdecimal",
    "nanobind",
    "openssl",
    "robin-map",
    "xz",
    "zlib",
}
SOXR_FILES = {"_internal/soxr/__init__.py", "_internal/soxr/_version.py"}


def stage_sources(offline: bool) -> None:
    cache = ROOT / "build/license-inputs"
    cache.mkdir(parents=True, exist_ok=True)
    sources = STAGE / "sources"
    sources.mkdir(exist_ok=True)
    assets = json.loads(SOURCE_MANIFEST.read_text(encoding="utf-8"))
    soxr = distribution("soxr").version
    if set(assets) != {f"soxr-{soxr}.tar.gz", "eigen.zip"} or (
        distribution("onnxruntime-directml").version != "1.23.0"
    ):
        raise ValueError("Review source versions before updating SoXR or ONNX Runtime")
    for name, spec in assets.items():
        if not spec["url"].startswith(
            ("https://github.com/eigen-mirror/eigen/", "https://files.pythonhosted.org/")
        ):
            raise ValueError("Unexpected upstream source URL")
        fetch(cache / name, spec, offline)
        shutil.copyfile(cache / name, sources / name)
    shutil.copyfile(SOURCE_MANIFEST, sources / "sources.json")
    shutil.copyfile(ROOT / "docs/third-party-sources.md", sources / "README.md")
    with ZipFile(sources / "eigen.zip") as archive:
        mpl = next(n for n in archive.namelist() if n.endswith("/COPYING.MPL2"))
        (STAGE / "licenses/Eigen-MPL-2.0.txt").write_bytes(archive.read(mpl))
    with tarfile.open(sources / f"soxr-{soxr}.tar.gz") as archive:
        for path in SOXR_FILES:
            member = archive.extractfile(f"soxr-{soxr}/src/soxr/{Path(path).name}")
            if not member or member.read().splitlines() != (STAGE / path).read_bytes().splitlines():
                raise ValueError(f"SoXR source mismatch: {path}")
    if not (STAGE / "_internal/soxr/soxr_ext.pyd").is_file():
        raise ValueError("Missing external SoXR extension")
    exe = CArchiveReader(str(STAGE / "_internal/VinsEngine.exe"))
    pyz = exe.open_embedded_archive(next(k for k in exe.toc if k.endswith(".pyz")))
    if any(name.split(".")[0] == "soxr" for name in pyz.toc):
        raise ValueError("SoXR must be replaceable outside the executable")


def stage_assets(iscc: Path, offline: bool) -> None:
    policy = run_path(str(ROOT / "packaging/windows/runtime.py"))
    internal = STAGE / "_internal"
    if STAGE.resolve() != STAGE or not (STAGE / "VinsEngine.exe").is_file() or internal.exists():
        raise ValueError("Expected a fresh flat PyInstaller build")
    files = list(STAGE.iterdir())
    internal.mkdir()
    for path in files:
        path.rename(internal / path.name)
    shutil.copyfile(ROOT / "build/launcher/VinsAudio.exe", STAGE / "VinsAudio.exe")
    policy["use_system_runtime"](internal)
    policy["verify_runtime"](STAGE)
    (STAGE / "portable.flag").write_text(
        "Keep this file beside VinsAudio.exe to store settings and profiles in data/.\n",
        encoding="utf-8",
    )
    licenses = STAGE / "licenses"
    licenses.mkdir(exist_ok=True)
    stage_sources(offline)
    for component in NOTICES:
        file = ROOT / "licenses" / f"{component}.txt"
        if not file.read_bytes().strip():
            raise ValueError(f"Empty license: {file}")
        shutil.copyfile(file, licenses / file.name)
    for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
        shutil.copyfile(ROOT / name, STAGE / name)
    shutil.copyfile(iscc.parent / "license.txt", licenses / "Inno-Setup.txt")
    if (STAGE / "LICENSE").read_bytes() != (licenses / "Apache-2.0.txt").read_bytes():
        raise ValueError("Inconsistent Apache license texts")
    base = Path(sys.base_prefix)
    shutil.copyfile(base / "LICENSE.txt", licenses / "Python.txt")
    tk_license = base / "tcl/tk8.6/license.terms"
    shutil.copyfile(tk_license, licenses / "Tk.txt")
    for package in [
        "numpy",
        "onnxruntime-directml",
        "sounddevice",
        "soxr",
        "cffi",
        "pycparser",
        "pyreadline3",
        "pyinstaller",
    ]:
        dist = distribution(package)
        found = False
        for file in dist.files or []:
            if not (
                file.name.lower().startswith(("license", "copying", "thirdpartynotices"))
                and (".dist-info/" in str(file) or str(file).startswith("onnxruntime/"))
            ):
                continue
            label = file.name.removesuffix(".txt").removesuffix(".md")
            shutil.copyfile(dist.locate_file(file), licenses / f"{package}-{label}.txt")
            found = True
        if not found:
            raise FileNotFoundError(f"License missing for {package}")
    for name in (
        "soxr-COPYING.LGPL",
        "soxr-LICENSE-libsoxr",
        "soxr-LICENSE-PFFFT",
        "onnxruntime-directml-ThirdPartyNotices",
        "onnxruntime-directml-LICENSE",
    ):
        if not (licenses / f"{name}.txt").read_bytes().strip():
            raise ValueError(f"Missing notice: {name}")
    models = STAGE / "models"
    models.mkdir(exist_ok=True)
    manifest = ROOT / "models/manifest.json"
    shutil.copyfile(manifest, models / "manifest.json")
    files = json.loads(manifest.read_text(encoding="utf-8"))
    for name, spec in files.items():
        dest = models / name
        shutil.copyfile(ROOT / "models" / name, dest)
        with dest.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != spec["sha256"]:
                raise ValueError(f"Corrupt model {name}")
    for path in STAGE.rglob("*"):
        if path.relative_to(STAGE).as_posix() in SOXR_FILES:
            continue
        if path.suffix.lower() in {
            ".wav",
            ".flac",
            ".mp3",
            ".ogg",
            ".py",
            ".pyw",
            ".log",
            ".bak",
            ".env",
        } or path.name.lower() in {"data", "profiles", "samples", "settings.json"}:
            raise ValueError(f"Private or development file in build: {path.name}")
        if path.suffix == ".onnx" and path.parent != models:
            raise ValueError(f"Unexpected model: {path.name}")
    if {p.name for p in models.iterdir()} != set(files) | {"manifest.json"}:
        raise ValueError("Unexpected content in model folder")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--iscc", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    stage_assets(args.iscc, args.offline)
