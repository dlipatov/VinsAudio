"""Build the Windows preflight and keep Visual C++ runtime DLLs out of the app."""

import hashlib
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build/launcher"
DLLS = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")
MINIMUM = (14, 44)
URL = "https://aka.ms/vc14/vc_redist.x64.exe"

# The NumPy 2.2.6 wheel references a private copy of msvcp140.dll. Only change
# this import in the two known, unsigned NumPy extensions in the staging tree.
ALIAS = b"msvcp140-263139962577ecda4cd9469ca360a746.dll"
NUMPY = {
    "numpy/fft/_pocketfft_umath.cp312-win_amd64.pyd": "25cc37acd3d849c0fde1e0dc0112979dec4ec4279b7826d1a45395fe966068c9",
    "numpy/_core/_multiarray_umath.cp312-win_amd64.pyd": "d98a8f4ce703bf7158f639d24ff4a55ece2753a306a3f7074b4fa670660afee5",
}


def excluded(name: str) -> bool:
    name = name.lower()
    return name.endswith(".dll") and (
        name.startswith(("api-ms-win-", "ucrtbase", "msvcp", "vcruntime", "concrt", "vcomp"))
        or name.endswith("-asio.dll")
    )


def select_binaries(entries, python: Path, packages: Path):
    result = []
    for dest, src, kind in entries:
        if excluded(Path(dest).name) or excluded(Path(src).name):
            continue
        path = Path(src).resolve(strict=True)
        if path.suffix.lower() in {".dll", ".pyd"}:
            if not (path.is_relative_to(python) or path.is_relative_to(packages)):
                raise ValueError(f"Untrusted native dependency: {path}")
        result.append((dest, str(path), kind))
    return result


def use_system_runtime(internal: Path) -> None:
    for name, digest in NUMPY.items():
        path = internal / name
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest or data.count(ALIAS + b"\0") != 1:
            raise ValueError(f"Review NumPy wheel before packaging: {name}")
        path.write_bytes(data.replace(ALIAS, b"msvcp140.dll".ljust(len(ALIAS), b"\0")))


def imports(path: Path) -> set[str]:
    import pefile

    with pefile.PE(str(path), fast_load=True) as image:
        image.parse_data_directories(directories=[1, 13])
        return {
            entry.dll.decode("ascii").lower()
            for group in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT")
            for entry in getattr(image, group, [])
        }


def verify_runtime(stage: Path) -> None:
    required = set()
    for path in stage.rglob("*"):
        if excluded(path.name) or path.name.lower().startswith("vc_redist"):
            raise ValueError(f"Unexpected redistributable: {path}")
        if path.suffix.lower() not in {".dll", ".exe", ".pyd"}:
            continue
        deps = imports(path)
        if path.name == "VinsAudio.exe" and deps - {
            "kernel32.dll",
            "user32.dll",
            "shell32.dll",
            "version.dll",
        }:
            raise ValueError(f"Launcher must use only Windows components: {deps}")
        required.update(n for n in deps if n.startswith(("msvcp", "vcruntime", "vcomp", "concrt")))
    if required != set(DLLS):
        raise ValueError(f"Review Visual C++ prerequisites: {required}")


def build_launcher(version: str, numbers: str) -> None:
    common = Path(os.environ["ProgramFiles(x86)"])
    vswhere = common / "Microsoft Visual Studio/Installer/vswhere.exe"
    vs = subprocess.check_output(
        [
            vswhere,
            "-latest",
            "-products",
            "*",
            "-requires",
            "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
            "-property",
            "installationPath",
            "-utf8",
        ],
        encoding="utf-8-sig",
    ).strip()
    if not vs:
        raise RuntimeError("Install Visual Studio C++ x64 Build Tools")
    vc = Path(vs) / "VC"
    toolset = (vc / "Auxiliary/Build/Microsoft.VCToolsVersion.default.txt").read_text().strip()
    tools = vc / "Tools/MSVC" / toolset
    compiler = tools / "bin/Hostx64/x64"
    sdk = common / "Windows Kits/10"
    kit = max(
        p.name
        for p in (sdk / "Include").glob("10.*")
        if (sdk / "bin" / p.name / "x64/rc.exe").is_file()
    )
    inc = sdk / "Include" / kit
    includes = [
        f"/I{d}" for d in (BUILD, tools / "include", inc / "um", inc / "shared", inc / "ucrt")
    ]
    BUILD.mkdir(parents=True, exist_ok=True)
    (BUILD / "version.h").write_text(
        f'#define APP_VERSION "{version}"\n#define APP_NUMBERS {numbers.replace(".", ",")},0\n',
        encoding="ascii",
    )
    major, minor = MINIMUM
    names = ", ".join(f'L"{dll}"' for dll in DLLS)
    (BUILD / "requirements.h").write_text(
        f'#define MIN_VERSION_TEXT L"{major}.{minor}"\n#define REQUIRED_VERSION {major * 65536 + minor}u\n'
        f'#define DOWNLOAD_URL L"{URL}"\nstatic LPCWSTR const requiredDlls[] = {{{names}}};\n',
        encoding="ascii",
    )
    subprocess.run(
        [
            sdk / "bin" / kit / "x64/rc.exe",
            "/nologo",
            *includes,
            "/fo",
            BUILD / "launcher.res",
            "packaging/windows/launcher.rc",
        ],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(
        [
            compiler / "cl.exe",
            "/nologo",
            "/utf-8",
            "/W4",
            "/WX",
            "/O1",
            "/Zl",
            "/c",
            *includes,
            f"/Fo{BUILD / 'launcher.obj'}",
            "packaging/windows/launcher.c",
        ],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(
        [
            compiler / "link.exe",
            "/nologo",
            "/nodefaultlib",
            "/entry:start",
            "/subsystem:windows",
            "/dynamicbase",
            "/nxcompat",
            "/highentropyva",
            f"/libpath:{sdk / 'Lib' / kit / 'um/x64'}",
            BUILD / "launcher.obj",
            BUILD / "launcher.res",
            "kernel32.lib",
            "version.lib",
            "shell32.lib",
            "user32.lib",
            f"/out:{BUILD / 'VinsAudio.exe'}",
        ],
        cwd=ROOT,
        check=True,
    )


if __name__ == "__main__":
    from runpy import run_path

    release = run_path(str(ROOT / "src/vins_audio/__init__.py"))
    build_launcher(release["RELEASE"], release["__version__"])
