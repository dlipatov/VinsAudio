"""Build the windowed app. Only the explicit release assets are copied afterwards."""
import sys
from pathlib import Path
from runpy import run_path
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.win32.versioninfo import load_version_info_from_text_file

root = Path(SPECPATH).parents[1]
a = Analysis(
    [str(root/"src/vins_audio/__main__.py")],
    pathex=[str(root/"src")],
    binaries=collect_dynamic_libs("onnxruntime"),
    module_collection_mode={"soxr": "py"},
    hiddenimports=["_cffi_backend"],
    excludes=["pytest","scipy","torch","onnxruntime.tools","onnxruntime.transformers","onnxruntime.quantization"],
)
policy = run_path(str(root / "packaging/windows/runtime.py"))
a.binaries = policy["select_binaries"](
    a.binaries,
    Path(sys.base_prefix).resolve(),
    (Path(sys.prefix) / "Lib/site-packages").resolve(),
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="VinsEngine", console=False, contents_directory=".",
    version=load_version_info_from_text_file(str(root/"build/version.txt")),
    icon=str(root/"assets/icons/vins_audio.ico"), upx=False,
)
coll = COLLECT(exe,a.binaries,a.datas,name="VinsAudio",upx=False)
