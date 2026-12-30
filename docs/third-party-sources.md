# Replacing Python-SoXR in VINS Audio on Windows x64

The installed `sources` directory contains the original, unmodified upstream archives. See `sources.json` there for URLs, sizes and SHA-256. These archives are for developers. The application does not open them or require a system Python installation.

## Python-SoXR 1.0.0 and libsoxr

Python-SoXR and its bundled libsoxr are covered by LGPL-2.1-or-later. The license text is in `licenses/soxr-COPYING.LGPL.txt`. The library is used for sample rate conversion. You may modify the application for your own use and reverse engineer it to debug those changes in accordance with LGPL § 6. This permission applies to the extent of the applicable rights and does not relicense separate Microsoft products.

The archive `soxr-1.0.0.tar.gz` includes the Python package, upstream's modified libsoxr, C++ bindings, interface files, pyproject.toml and CMake scripts. VINS uses the standard Python wheel with the library linked into `soxr_ext.pyd`. Both the Python modules and the extension are outside the executable. No VINS source or signing key is needed to replace them.

Work on a copy of the complete portable directory. Close VINS. To change only the Python code, edit the files in `_internal/soxr` directly. To rebuild the extension, use Python 3.12 x64, Visual Studio 2022 with the C++ desktop workload, a Windows SDK and CMake on PATH. The following PowerShell commands start in the portable folder. Installing build tools requires network access or a local wheel cache.

```powershell
py -3.12 -m venv .rebuild
$py = ".\.rebuild\Scripts\python.exe"
& $py -m pip install nanobind==2.7.0 scikit-build-core==0.11.6 setuptools==80.10.2 setuptools-scm==8.3.1
$env:CMAKE_GENERATOR = "Visual Studio 17 2022"
tar -xf sources\soxr-1.0.0.tar.gz -C .rebuild
# Make any interface-compatible changes in .rebuild\soxr-1.0.0 now.
& $py -m pip wheel --no-build-isolation --no-deps --wheel-dir .rebuild\wheel .rebuild\soxr-1.0.0
$wheel = Get-Item .rebuild\wheel\soxr-*.whl
& $py -m pip install --no-deps --target .rebuild\replacement $wheel.FullName
Copy-Item .rebuild\replacement\soxr\* -Destination _internal\soxr -Recurse -Force
$test = Start-Process .\VinsAudio.exe -ArgumentList '--self-test' -Wait -PassThru
$test.ExitCode
```

Zero means the offline test succeeded. It does not open a microphone or a playback device. Keep a backup of changes because upgrading may replace these files. Changing sample rate conversion can affect performance and audio quality.

## Eigen

The complete [Eigen source tree](https://github.com/eigen-mirror/eigen/tree/1d8b82b0740839c0de7f1242a3585e3390ff5f33) is in `eigen.zip`. Its revision comes from the [ONNX Runtime 1.23.0 build dependency list](https://github.com/microsoft/onnxruntime/blob/be835efc56/cmake/deps.txt). Covered files are supplied under MPL-2.0. See `licenses/Eigen-MPL-2.0.txt`, the headers of individual files and the COPYING files in the archive for additional terms.
