$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$electron = Join-Path $PSScriptRoot 'electron'
$version = (Get-Content (Join-Path $electron 'package.json') -Raw -Encoding UTF8 | ConvertFrom-Json).version
$stage = Get-ChildItem (Join-Path $PSScriptRoot 'build/release') -Directory |
    Where-Object { $_.Name -like "Pomoshchnik-bibliotekarya-$version-*" } |
    Sort-Object Name -Descending | Select-Object -First 1
if (-not $stage) { throw "Build the portable release $version first" }
$env:CSC_IDENTITY_AUTO_DISCOVERY = 'false'
Push-Location $electron
try {
    & (Join-Path $electron 'node_modules/.bin/electron-builder.cmd') --prepackaged $stage.FullName --win nsis --config (Join-Path $electron 'builder.json')
    if ($LASTEXITCODE -ne 0) { throw 'Installer build failed' }
} finally { Pop-Location }
$installer = Join-Path $root "data/releases/desktop/Pomoshchnik-bibliotekarya-Setup-$version.exe"
if (-not (Test-Path $installer)) { throw "Installer missing: $installer" }
Write-Output "INSTALLER: $installer"
Write-Output "SHA256: $((Get-FileHash $installer -Algorithm SHA256).Hash)"
