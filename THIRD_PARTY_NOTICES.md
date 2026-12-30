# Third-party notices

The original VINS Audio work is offered under Apache-2.0. See LICENSE and NOTICE.
Third-party software and model weights retain their own terms.
The Windows build includes license texts in `licenses/`. The Git repository
contains the model manifest and download tool. Model weights stay outside Git.

**This product uses Python-SoXR and libsoxr under LGPL-2.1-or-later.**
The Windows packages include the corresponding library source, build scripts
and instructions in `sources/`. You can modify the application for your own
use and reverse engineer it to debug these modifications under LGPL § 6.
The `_internal/soxr` package and its native extension are replaceable.
See `licenses/soxr-COPYING.LGPL.txt`. Independent Microsoft components remain
subject to their respective terms.

| Component | Origin and terms |
|---|---|
| VoxLock model v2 and streaming algorithm | [Arbaz Siddiqui](https://github.com/arbazsiddiqui/voxlock), [weights](https://huggingface.co/arbazsiddiqui/voxlock/tree/2413b292bc2c337bfc19a9802aaf3e011e68e9c4), Apache-2.0. The Python streaming adapter in `src/vins_audio/models/stream.py` adapts enrollment, recurrent state and overlap-add from 1.4.0 for local-only inference and fixed DirectML blocks. |
| DPDFNet Baseline | [Ceva-IP](https://huggingface.co/Ceva-IP/DPDFNet/tree/dd6818d00f50c836fed43a6243ebe49116de5964), Apache-2.0 |
| ONNX Runtime DirectML | [Microsoft](https://github.com/microsoft/onnxruntime), MIT with bundled third-party notices. The source of covered [Eigen files](https://github.com/eigen-mirror/eigen/tree/1d8b82b0740839c0de7f1242a3585e3390ff5f33) is provided in `sources/eigen.zip` under MPL-2.0 and the terms indicated in the archive. |
| DirectML | [Microsoft.AI.DirectML 1.15.4](https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4), Microsoft Software License Terms for Windows. See the included DirectML notices and [Microsoft privacy statement](https://privacy.microsoft.com/privacystatement). |
| Windows prerequisite | Install [Microsoft Visual C++ Redistributable v14 x64](https://aka.ms/vc14/vc_redist.x64.exe) (14.44 or later) separately under [Microsoft’s terms](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist). Neither the redistributable installer nor its runtime DLLs are included. |
| CPython, Tcl/Tk | [Python](https://www.python.org/), PSF and included licenses, [Tcl/Tk](https://www.tcl.tk/software/tcltk/license.html) |
| CPython native components | [Additional credits](https://docs.python.org/3.12/license.html), libffi and Expat (MIT), libmpdec (BSD-2-Clause), OpenSSL 3 (Apache-2.0), zlib (Zlib), bzip2 and liblzma (XZ 5.2.5). See the corresponding notices under `licenses/`. |
| NumPy | [NumPy](https://numpy.org/), BSD-3-Clause with OpenBLAS, LAPACK and GCC runtime notices and exception. See numpy-LICENSE.txt. In both Windows builds, the NumPy 2.2.6 _multiarray_umath and _pocketfft_umath extensions use the system msvcp140.dll in place of the private wheel DLL. |
| sounddevice, PortAudio | [Matthias Geier](https://python-sounddevice.readthedocs.io/), [PortAudio](https://www.portaudio.com/), MIT. Only the standard non-ASIO PortAudio DLL is shipped. |
| CFFI and pycparser | [CFFI 2.1.1](https://pypi.org/project/cffi/2.1.1/), MIT-0 and [pycparser](https://github.com/eliben/pycparser), BSD-3-Clause |
| pyreadline3 | [pyreadline3](https://pypi.org/project/pyreadline3/), BSD-3-Clause |
| Python-SoXR | [Sources for soxr 1.0.0](https://pypi.org/project/soxr/1.0.0/#files), LGPL-2.1-or-later, with libsoxr and PFFFT notices. The bindings use [nanobind](https://github.com/wjakob/nanobind) (BSD-3-Clause) and robin-map (MIT). |
| PyInstaller bootloader | [PyInstaller](https://pyinstaller.org/), GPL-2.0-or-later with the bootloader exception, Apache-2.0 runtime hooks |
| Windows installer | [Inno Setup](https://jrsoftware.org/), Jordan Russell and Martijn Laan. See licenses/Inno-Setup.txt. |

See `models/manifest.json` for the versions, locations and hashes of the ONNX files.
No SoloMic code, recordings, profiles or third-party virtual audio drivers are distributed.
