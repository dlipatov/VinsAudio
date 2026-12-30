. "$PSScriptRoot\common.ps1"
Push-Location $Root
try {
    Invoke-Checked $Python -m ruff format --check .
    Invoke-Checked $Python -m ruff check .
    Invoke-Checked $Python -m mypy src
    New-Item -ItemType Directory -Force build | Out-Null
    $TestTemp = Join-Path $Root ("build\pytest-" + [guid]::NewGuid().ToString('N'))
    Invoke-Checked $Python -m pytest "--basetemp=$TestTemp" --cov=vins_audio --cov-report=term-missing
    Invoke-Checked $Python -m coverage report '--include=*/audio/*,*/application/*,*/models/*,*/processing/*,*/profiles/*,*/config/*' --fail-under=85
    Invoke-Checked $Python scripts/download_models.py --verify
    Invoke-Checked $Python -m vins_audio --self-test
} finally {
    Pop-Location
}
