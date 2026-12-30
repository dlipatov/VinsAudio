param(
    [switch]$Gpu,
    [string]$Artifacts = "$PSScriptRoot\..\dist",
    [string]$BaseArtifacts
)
$ErrorActionPreference = 'Stop'

function Get-VerifiedRelease {
    param([string]$Folder)
    $folderPath = (Resolve-Path -LiteralPath $Folder).Path
    $sums = Get-Content -LiteralPath (Join-Path $folderPath 'SHA256SUMS.txt')
    $pattern = '^[a-f0-9]{64}  VinsAudio-Setup-(\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[1-9]\d+)|\d+\.\d+\.\d+)-x64\.exe$'
    $entries = @($sums | Where-Object { $_ -match $pattern })
    if ($entries.Count -ne 1) {throw 'Expected one installer in SHA256SUMS.txt'}
    $version = [regex]::Match($entries[0], $pattern, 'IgnoreCase').Groups[1].Value
    $setup = Join-Path $folderPath "VinsAudio-Setup-$version-x64.exe"
    $zip = Join-Path $folderPath "VinsAudio-Portable-$version-x64.zip"
    foreach ($file in $setup,$zip,"$folderPath\THIRD_PARTY_NOTICES.md") {
        $hash = (Get-FileHash -LiteralPath $file).Hash
        if ($sums -notcontains "$hash  $([IO.Path]::GetFileName($file))") {throw "Hash mismatch: $file"}
    }
    return @{Setup=$setup; Zip=$zip; Version=[version]($version.Replace('-', '.'))}
}

function Assert-ReleaseContents {
    param([string]$Folder)
    foreach ($item in 'LICENSE','NOTICE','THIRD_PARTY_NOTICES.md','licenses\soxr-COPYING.LGPL.txt',
            'licenses\Eigen-MPL-2.0.txt','licenses\Inno-Setup.txt','sources\README.md',
            '_internal\VinsEngine.exe','_internal\soxr\__init__.py','_internal\soxr\_version.py','_internal\soxr\soxr_ext.pyd') {
        if ((Get-Item -LiteralPath (Join-Path $Folder $item)).Length -eq 0) {throw "Empty file: $item"}
    }
    $sources = Get-Content -Raw -LiteralPath "$Folder\sources\sources.json" | ConvertFrom-Json
    foreach ($name in 'soxr-1.0.0.tar.gz','eigen.zip') {
        if ((Get-FileHash -LiteralPath "$Folder\sources\$name").Hash -ne $sources.$name.sha256) {
            throw "Source hash mismatch: $name"
        }
    }
    $excluded = Get-ChildItem -LiteralPath "$Folder\_internal" -Recurse -File |
        Where-Object { $_.Name -match '^(api-ms-win-.*|ucrtbase|msvcp.*|vcruntime.*|concrt.*|vcomp.*|.*-asio)\.dll$|^vc_redist' }
    if ($excluded) {throw "Unexpected system or ASIO files: $excluded"}
}

function New-TestProfile {
    param([string]$File)
    # Five seconds of generated PCM, mono, 16 kHz, 16 bits.
    $writer = [IO.BinaryWriter]::new([IO.File]::Create($File))
    try {
        $writer.Write([Text.Encoding]::ASCII.GetBytes('RIFF'))
        $writer.Write(160036)
        $writer.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt '))
        $writer.Write(16)
        $writer.Write([int16]1)
        $writer.Write([int16]1)
        $writer.Write(16000)
        $writer.Write(32000)
        $writer.Write([int16]2)
        $writer.Write([int16]16)
        $writer.Write([Text.Encoding]::ASCII.GetBytes('data'))
        $writer.Write(160000)
        for ($i=0; $i -lt 80000; $i++) {
            $writer.Write([int16](3000 * [math]::Sin($i * 0.11)))
        }
    } finally { $writer.Dispose() }
}

function Invoke-ReleaseProcess {
    param([string]$File, [string[]]$Options)
    $proc = Start-Process -FilePath $File -ArgumentList $Options -WindowStyle Hidden -WorkingDirectory $Scratch -Wait -PassThru
    if ($proc.ExitCode -ne 0) {throw "$File failed with exit code $($proc.ExitCode)"}
}

if (Test-Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{1A71F236-309B-43F8-88C9-6FBE9D9B6FE5}_is1') {
    throw 'Use a separate test account without an existing VINS Audio installation.'
}
$Release = Get-VerifiedRelease $Artifacts
$Setup = $Release.Setup
$Zip = $Release.Zip
$FirstSetup = $Setup
if ($BaseArtifacts) {
    $BaseRelease = Get-VerifiedRelease $BaseArtifacts
    if ($BaseRelease.Version -ge $Release.Version) {throw 'Target release must be newer than the base build'}
    $FirstSetup = $BaseRelease.Setup
}
$Scratch = Join-Path $env:TEMP ("VinsAudio-smoke-" + [guid]::NewGuid().ToString('N'))
$OldData = $env:VINS_AUDIO_DATA
$OldModels = $env:VINS_AUDIO_MODELS
$OldPath = $env:Path
try {
    New-Item -ItemType Directory -Path $Scratch | Out-Null
    Write-Output "Test folder: $Scratch"
    $Installed = Join-Path $Scratch 'Installed app'
    $Portable = Join-Path $Scratch 'Portable app'
    $env:VINS_AUDIO_MODELS = $null
    $env:VINS_AUDIO_DATA = Join-Path $Scratch 'User data'
    $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
    $TestArgs = @('--self-test')
    if ($Gpu) { $TestArgs += '--gpu' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($Zip,$Portable)
    Assert-ReleaseContents $Portable
    if (!(Test-Path -LiteralPath "$Portable\portable.flag") -or (Test-Path -LiteralPath "$Portable\data")) {
        throw 'Portable must have its marker and no pre-existing user data'
    }
    Invoke-ReleaseProcess "$Portable\VinsAudio.exe" @('--check-runtime')
    Invoke-ReleaseProcess "$Portable\VinsAudio.exe" $TestArgs
    Write-Output 'Portable passed'
    $InstallArgs = @('/VERYSILENT','/SUPPRESSMSGBOXES','/VINSTEST=1','/NORESTART','/NOICONS','/NOCLOSEAPPLICATIONS',"/LOG=`"$Scratch\install.log`"","/DIR=`"$Installed`"")
    Invoke-ReleaseProcess $FirstSetup $InstallArgs
    Invoke-ReleaseProcess "$Installed\VinsAudio.exe" $TestArgs
    Write-Output 'Install passed'
    $ImportSource = Join-Path $Scratch 'Profile import'
    New-Item -ItemType Directory -Path "$ImportSource\Samples" | Out-Null
    Set-Content -LiteralPath "$ImportSource\Samples\settings.json" -Value '{"volume":"92","profile":"Test.wav"}' -Encoding ascii
    New-TestProfile "$ImportSource\Samples\Test.wav"
    $ProfileHash = (Get-FileHash -LiteralPath "$ImportSource\Samples\Test.wav").Hash
    Invoke-ReleaseProcess "$Installed\VinsAudio.exe" @('--migrate-from',"`"$ImportSource`"")
    $Config = Join-Path $env:VINS_AUDIO_DATA 'settings.json'
    $Migrated = (Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json).settings
    if ($Migrated.volume -ne '92' -or $Migrated.profile -ne 'Test.wav') {throw 'Migration failed'}
    $Sample = Join-Path $env:VINS_AUDIO_DATA 'profiles\Test.wav'
    if ((Get-FileHash -LiteralPath $Sample).Hash -ne $ProfileHash) {throw 'Profile migration failed'}
    $Before = (Get-FileHash -LiteralPath $Config).Hash
    Invoke-ReleaseProcess $Setup $InstallArgs
    Assert-ReleaseContents $Installed
    if (Test-Path -LiteralPath "$Installed\portable.flag") {throw 'Installer included portable marker'}
    Invoke-ReleaseProcess "$Installed\VinsAudio.exe" $TestArgs
    if ((Get-FileHash -LiteralPath $Config).Hash -ne $Before) {throw 'Reinstall changed user settings'}
    if ((Get-FileHash -LiteralPath $Sample).Hash -ne $ProfileHash) {throw 'Profile changed during setup'}
    if ((Get-FileHash -LiteralPath "$Installed\VinsAudio.exe").Hash -ne (Get-FileHash -LiteralPath "$Portable\VinsAudio.exe").Hash) {
        throw 'Installed executable differs from portable release'
    }
    # TEMP may use an 8.3 alias while FullName expands it to the long path.
    foreach ($relative in (Get-ChildItem -LiteralPath $Portable -File -Recurse -Name)) {
        if ($relative -eq 'portable.flag') {continue}
        $source = Join-Path $Portable $relative
        $other = Join-Path $Installed $relative
        if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $other).Hash) {
            throw "Installed file differs from portable release: $relative"
        }
    }
    Write-Output 'Package contents, reinstall and profile import passed'
    Invoke-ReleaseProcess "$Installed\unins000.exe" @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART')
    if (Test-Path -LiteralPath "$Installed\VinsAudio.exe") {throw 'Uninstall failed'}
    if ((Get-FileHash -LiteralPath $Config).Hash -ne $Before) {throw 'Uninstall changed user settings'}
    if ((Get-FileHash -LiteralPath $Sample).Hash -ne $ProfileHash) {throw 'Uninstall changed user profile'}
    Write-Output 'Uninstall passed'

    # The two extractions share neither application data nor the installed profile.
    $env:VINS_AUDIO_DATA = Join-Path $Scratch 'Unexpected data'
    $env:VINS_AUDIO_MODELS = Join-Path $Scratch 'Missing models'
    $Second = Join-Path $Scratch 'Portable B'
    [IO.Compression.ZipFile]::ExtractToDirectory($Zip,$Second)
    foreach ($folder in $Portable,$Second) {
        $level = if ($folder -eq $Portable) {'67'} else {'31'}
        $settings = @{volume=$level; profile='Test.wav'} | ConvertTo-Json
        Set-Content -LiteralPath "$ImportSource\Samples\settings.json" -Value $settings -Encoding ascii
        Invoke-ReleaseProcess "$folder\VinsAudio.exe" @('--migrate-from',"`"$ImportSource`"")
        Invoke-ReleaseProcess "$folder\VinsAudio.exe" $TestArgs
        if ((Get-FileHash -LiteralPath "$folder\data\profiles\Test.wav").Hash -ne $ProfileHash) {throw 'Portable profile not local'}
        if (!(Test-Path -LiteralPath "$folder\data\logs\app.log")) {throw 'Missing portable log'}
        if ((Get-Content "$folder\data\settings.json" -Raw | ConvertFrom-Json).settings.volume -ne $level) {throw 'Incorrect portable settings'}
    }
    if ((Get-Content "$Portable\data\settings.json" -Raw | ConvertFrom-Json).settings.volume -ne '67') {throw 'Shared portable profile'}
    if ((Test-Path -LiteralPath $env:VINS_AUDIO_DATA) -or (Get-FileHash -LiteralPath $Config).Hash -ne $Before) {
        throw 'Portable used external data'
    }
    Write-Output 'Two isolated portable profiles, local logs and bundled models passed'
} finally {
    $env:VINS_AUDIO_DATA = $OldData
    $env:VINS_AUDIO_MODELS = $OldModels
    $env:Path = $OldPath
}
