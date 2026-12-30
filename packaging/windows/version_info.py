"""Write PyInstaller Windows version metadata from the Python package version."""

from pathlib import Path
from runpy import run_path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

root = Path(__file__).resolve().parents[2]
release = run_path(str(root / "src/vins_audio/__init__.py"))
version = release["RELEASE"]
numbers = (*map(int, release["__version__"].split(".")), 0)
fields = {
    "ProductName": "VINS Audio",
    "FileDescription": "VINS Engine",
    "OriginalFilename": "VinsEngine.exe",
    "ProductVersion": version,
    "FileVersion": version,
}
info = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=numbers,
        prodvers=numbers,
        mask=0x3F,
        flags=0,
        OS=0x40004,
        fileType=1,
        subtype=0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in fields.items()])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)
(root / "build").mkdir(exist_ok=True)
(root / "build/version.txt").write_text(str(info), encoding="utf-8")
