param([string]$Interpreter, [switch]$Offline, [switch]$SkipModels)
. "$PSScriptRoot\common.ps1"
$PriorPipNoIndex = $env:PIP_NO_INDEX
Push-Location $Root
try {
    if (-not (Test-Path -LiteralPath $Python)) {
        if ($Interpreter) {
            Invoke-Checked $Interpreter -m venv .venv
        } else {
            Invoke-Checked py -3.12 -m venv .venv
        }
    }
    Invoke-Checked $Python -c "import struct,sys,tkinter; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 and sys.prefix!=sys.base_prefix, 'Use Python 3.12 x64 in .venv'"
    if ($Offline) { $env:PIP_NO_INDEX='1' }
    Invoke-Checked $Python -m pip install -r requirements/development.lock -r requirements/benchmark.lock
    Invoke-Checked $Python -m pip install --no-build-isolation --no-deps -e .
    Invoke-Checked $Python -m pip check
    if (-not $SkipModels) {
        if ($Offline) { Invoke-Checked $Python scripts/download_models.py --verify }
        else { Invoke-Checked $Python scripts/download_models.py }
        Invoke-Checked $Python -m vins_audio --self-test
    }
} finally {
    $env:PIP_NO_INDEX = $PriorPipNoIndex
    Pop-Location
}
