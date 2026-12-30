param([string]$Iscc, [switch]$Offline)
. "$PSScriptRoot\common.ps1"
$PriorPipNoIndex = $env:PIP_NO_INDEX
$PriorPath = $env:Path
Push-Location $Root
try {
    & "$PSScriptRoot\check.ps1"
    # Packaging needs the license beside the compiler. PATH can contain a Chocolatey shim.
    $Candidates = if ($Iscc) {
        (Resolve-Path -LiteralPath $Iscc).Path
    } else {
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        (Get-Command ISCC.exe -All -CommandType Application -ErrorAction SilentlyContinue).Source
    }
    $Iscc = $Candidates | Where-Object {
        $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $_) 'license.txt') -PathType Leaf)
    } | Select-Object -First 1
    if (-not $Iscc) {throw 'Install Inno Setup 6 or pass -Iscc pointing to ISCC.exe beside license.txt'}
    $Builder = Join-Path $Root '.venv-build\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $Builder)) { Invoke-Checked $Python -m venv .venv-build }
    if ($Offline) { $env:PIP_NO_INDEX='1' }
    Invoke-Checked $Builder -m pip install -r requirements/build.lock
    Invoke-Checked $Builder -m pip check
    $Version, $Numbers = & $Python -c "from vins_audio import RELEASE, __version__; print(RELEASE); print(__version__)"
    if ($LASTEXITCODE -or $Version -notmatch '^\d{4}-\d{2}-\d{2,}$' -or $Numbers -notmatch '^\d+\.\d+\.\d+$') {throw 'Invalid version'}
    $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
    Invoke-Checked $Builder packaging/windows/runtime.py
    Invoke-Checked $Builder packaging/windows/version_info.py
    Invoke-Checked $Builder -m PyInstaller --noconfirm --clean --distpath build/standalone --workpath build/pyinstaller packaging/windows/vins_audio.spec
    $AssetArgs = @('scripts/release_assets.py', '--iscc', $Iscc)
    if ($Offline) { $AssetArgs += '--offline' }
    Invoke-Checked $Builder @AssetArgs
    $Stage = Join-Path $Root 'build\standalone\VinsAudio'
    $Test = Start-Process -FilePath "$Stage\VinsAudio.exe" -WindowStyle Hidden -ArgumentList '--self-test' -WorkingDirectory $env:TEMP -PassThru -Wait
    if ($Test.ExitCode -ne 0) { throw 'Standalone smoke test failed' }
    New-Item -ItemType Directory -Force dist | Out-Null
    Invoke-Checked $Iscc /Qp "/DAppVersion=$Version" "/DNumericVersion=$Numbers" packaging/windows/installer.iss
    $Archive = "dist\VinsAudio-Portable-$Version-x64.zip"
    & $Builder -c "import shutil,sys;shutil.make_archive(sys.argv[1][:-4],'zip',sys.argv[2])" $Archive $Stage
    if ($LASTEXITCODE -ne 0) {throw 'Portable ZIP failed'}
    Copy-Item -LiteralPath 'THIRD_PARTY_NOTICES.md' -Destination 'dist' -Force
    Get-FileHash -LiteralPath @("dist\VinsAudio-Setup-$Version-x64.exe",$Archive,'dist\THIRD_PARTY_NOTICES.md') |
        ForEach-Object { "$($_.Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($_.Path))" } |
        Set-Content -Encoding ascii -LiteralPath 'dist\SHA256SUMS.txt'
} finally {
    $env:PIP_NO_INDEX = $PriorPipNoIndex
    $env:Path = $PriorPath
    Pop-Location
}
