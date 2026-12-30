$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root '.venv\Scripts\python.exe'
$env:PYTHONUTF8 = '1'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'

function Invoke-Checked {
    param([string]$ProgramPath)
    & $ProgramPath @args
    if ($LASTEXITCODE -ne 0) { throw "$ProgramPath failed (exit $LASTEXITCODE)" }
}
