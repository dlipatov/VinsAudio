"""Offline guards for license-sensitive Windows packaging decisions."""

import json
import runpy
import tomllib
from pathlib import Path

import pytest

from vins_audio import package_version
from vins_audio.config.paths import storage_paths

ROOT = Path(__file__).resolve().parents[1]
POLICY = runpy.run_path(str(ROOT / "packaging/windows/runtime.py"))
SELECT = POLICY["select_binaries"]
DOWNLOAD = runpy.run_path(str(ROOT / "scripts/download_models.py"))


def test_portable_ignores_external_profile_and_models(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("VINS_AUDIO_DATA", str(tmp_path / "host"))
    monkeypatch.setenv("VINS_AUDIO_MODELS", str(tmp_path / "other"))
    for folder in (tmp_path / "first", tmp_path / "second"):
        assert storage_paths(folder, True) == (folder / "data", folder / "models")
    assert storage_paths(tmp_path, False) == (tmp_path / "host", tmp_path / "other")


def test_installed_profile_stays_available_after_relocation(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv("VINS_AUDIO_MODELS", raising=False)
    monkeypatch.delenv("VINS_AUDIO_DATA", raising=False)
    for folder in (tmp_path / "old", tmp_path / "new"):
        assert storage_paths(folder, False) == (tmp_path / "local/VinsAudio", folder / "models")


def test_calendar_release():
    assert package_version("2026-12-02") == "2026.12.2"
    assert package_version("2027-01-01") == "2027.1.1"
    assert package_version("2027-10-100") == "2027.10.100"
    for label in ("2027-13-01", "2027-00-01", "2027-01-00", "2027-01-1", "2027-01-65536"):
        with pytest.raises(ValueError):
            package_version(label)


def test_installer_runtime_prompt():
    # Inno Setup 6.2 otherwise reads the Russian messages in the local ANSI code page.
    installer = (ROOT / "packaging/windows/installer.iss").read_bytes()
    assert installer.startswith(b"\xef\xbb\xbf")
    prompt = installer.decode("utf-8-sig")
    assert "ru.RuntimeRequired=Установите" in prompt
    assert prompt.count(POLICY["URL"]) == 2


def test_project_license_and_notice():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "Apache-2.0"
    assert (ROOT / "LICENSE").read_bytes() == (ROOT / "licenses/Apache-2.0.txt").read_bytes()
    assert "LGPL-2.1-or-later" in (ROOT / "NOTICE").read_text(encoding="utf-8")


def test_only_system_runtime(tmp_path):
    entries = [
        (name, "unrelated-cache", "BINARY")
        for name in (
            *POLICY["DLLS"],
            "MSVCP140.dll",
            "ucrtbase.dll",
            "api-ms-win-core-x.dll",
            "lib-asio.dll",
            POLICY["ALIAS"].decode(),
        )
    ]
    assert SELECT(entries, tmp_path / "py", tmp_path / "packages") == []


def test_unexpected_path_dependency_fails(tmp_path):
    dll = tmp_path / "unknown.dll"
    dll.touch()
    with pytest.raises(ValueError, match="Untrusted"):
        SELECT([(dll.name, str(dll), "BINARY")], tmp_path / "py", tmp_path / "packages")


def test_unknown_numpy_version_is_untouched(tmp_path):
    extension = tmp_path / next(iter(POLICY["NUMPY"]))
    extension.parent.mkdir(parents=True)
    data = b"unexpected" + POLICY["ALIAS"]
    extension.write_bytes(data)
    with pytest.raises(ValueError, match="Review NumPy"):
        POLICY["use_system_runtime"](tmp_path)
    assert extension.read_bytes() == data


def test_source_archive_integrity_offline(tmp_path):
    sources = json.loads((ROOT / "packaging/windows/sources.json").read_text(encoding="utf-8"))
    assert set(sources) == {"soxr-1.0.0.tar.gz", "eigen.zip"}
    for name, spec in sources.items():
        path = tmp_path / name
        path.write_bytes(bytes(spec["size"]))
        with pytest.raises(ValueError, match="invalid asset"):
            DOWNLOAD["fetch"](path, spec, verify_only=True)
