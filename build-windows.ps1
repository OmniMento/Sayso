[CmdletBinding()]
param(
    [ValidatePattern('^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$')]
    [string] $Version = '0.0.0',
    [string] $OutputDirectory = (Join-Path $PSScriptRoot 'dist')
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$assets = Join-Path $PSScriptRoot 'assets'
$versionTemplate = Join-Path $PSScriptRoot 'windows\sayso-version.txt'
$configExample = Join-Path $PSScriptRoot 'windows\config.example.toml'
$tinyasrHelper = Join-Path $PSScriptRoot 'tools\sayso-tinyasr\target\release\sayso-tinyasr.exe'
$tinyasrLicenses = Join-Path $PSScriptRoot 'build\tinyasr-licenses'
$whisperDir = Join-Path $PSScriptRoot 'build\whisper-b5907'

$OutputDirectory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDirectory)
if (Test-Path -LiteralPath (Join-Path $OutputDirectory 'Sayso\config.toml')) {
    throw 'Move the portable config.toml outside the generated app folder before rebuilding.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    Push-Location (Join-Path $PSScriptRoot 'tools\sayso-tinyasr')
    try {
        cargo build --release --locked
        if ($LASTEXITCODE -ne 0) { throw 'TinyASR helper build failed.' }
    } finally {
        Pop-Location
    }
    & $python (Join-Path $PSScriptRoot 'tools\prepare-tinyasr-licenses.py')
    if ($LASTEXITCODE -ne 0) { throw 'TinyASR license collection failed.' }
    & $python (Join-Path $PSScriptRoot 'tools\prepare-whisper.py')
    if ($LASTEXITCODE -ne 0) { throw 'whisper.cpp runtime setup failed.' }
    New-Item -ItemType Directory -Force -Path build | Out-Null
    $versionFile = Join-Path $PSScriptRoot 'build\sayso-version.txt'
    $versionTuple = $Version.Replace('.', ', ') + ', 0'
    (Get-Content -LiteralPath $versionTemplate -Raw).Replace('0, 0, 0, 0', $versionTuple).Replace(
        '0.0.0.0', "$Version.0"
    ) | Set-Content -LiteralPath $versionFile -Encoding ASCII
    & $python -m PyInstaller --noconfirm --onedir --windowed --name Sayso `
        --icon (Join-Path $assets 'sayso.ico') --version-file $versionFile `
        --add-data "$(Join-Path $assets 'sayso.ico'):assets" `
        --add-data "$(Join-Path $assets 'sayso.png'):assets" `
        --add-data "${configExample}:windows" `
        --add-data "${tinyasrHelper}:tinyasr" `
        --add-data "${tinyasrLicenses}:tinyasr-licenses" `
        --add-data "${whisperDir}:whisper" `
        --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 `
        --distpath $OutputDirectory --specpath build launch_voice_input.pyw
    if ($LASTEXITCODE -ne 0) {
        throw 'Sayso build failed.'
    }
} finally {
    Pop-Location
}
