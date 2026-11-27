$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$version = (Get-Content (Join-Path $PSScriptRoot 'electron/package.json') -Raw -Encoding UTF8 | ConvertFrom-Json).version
$electronDist = Join-Path $PSScriptRoot 'electron/node_modules/electron/dist'
$backendDist = Join-Path $PSScriptRoot 'build/backend/FSEMBackend'
$buildRoot = Join-Path $PSScriptRoot 'build/release'
$releaseName = "Pomoshchnik-bibliotekarya-$version"
$stage = Join-Path $buildRoot "$releaseName-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
$downloads = Join-Path $projectRoot 'data/releases/desktop'
$archive = Join-Path $downloads "$releaseName.zip"

if (-not (Test-Path (Join-Path $electronDist 'electron.exe'))) { throw 'Electron missing' }
if (-not (Test-Path (Join-Path $backendDist 'FSEMBackend.exe'))) { throw 'Python backend missing' }
New-Item -ItemType Directory -Force -Path $stage, $downloads | Out-Null
Copy-Item -Path (Join-Path $electronDist '*') -Destination $stage -Recurse -Force
Rename-Item -LiteralPath (Join-Path $stage 'electron.exe') -NewName 'Помощник библиотекаря.exe'
$appExe = Join-Path $stage 'Помощник библиотекаря.exe'
& python (Join-Path $PSScriptRoot 'build_icon.py')
if ($LASTEXITCODE -ne 0) { throw 'Unable to compile app icon' }
$appIcon = Join-Path $PSScriptRoot 'electron/app.ico'
if (-not (Test-Path $appIcon)) { throw 'App icon missing' }
& node (Join-Path $PSScriptRoot 'electron/set_resources.cjs') $appExe $appIcon $version
if ($LASTEXITCODE -ne 0) { throw 'Unable to brand Windows executable' }

$appFolder = Join-Path $stage 'resources/app'
New-Item -ItemType Directory -Force -Path $appFolder | Out-Null
foreach ($name in @('main.cjs', 'preload.cjs', 'shell.html', 'settings.html', 'package.json')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "electron/$name") -Destination (Join-Path $appFolder $name)
}

$backendFolder = Join-Path $stage 'desktop_app/backend_bin'
New-Item -ItemType Directory -Force -Path $backendFolder | Out-Null
Copy-Item -Path (Join-Path $backendDist '*') -Destination $backendFolder -Recurse -Force

$logoFolder = Join-Path $stage 'data/logo/themes'
New-Item -ItemType Directory -Force -Path $logoFolder | Out-Null
Copy-Item -Path (Join-Path $projectRoot 'data/logo/themes/*') -Destination $logoFolder
New-Item -ItemType Directory -Force -Path (Join-Path $stage 'fsem_files') | Out-Null
Copy-Item -LiteralPath (Join-Path $projectRoot 'fsem_files/exportfsm.docx') -Destination (Join-Path $stage 'fsem_files/exportfsm.docx')
Copy-Item -LiteralPath (Join-Path $projectRoot 'legal') -Destination (Join-Path $stage 'legal') -Recurse

$forbidden = @(Get-ChildItem -LiteralPath $stage -Recurse -File | Where-Object {
    $_.Name -in @('.env', 'users.json', 'library.json', 'library_readers.json', 'library_loans.json', '.session.key')
})
if ($forbidden.Count) { throw "User data found in release: $($forbidden.Name -join ', ')" }

Compress-Archive -LiteralPath $stage -DestinationPath $archive -CompressionLevel Optimal -Force
$hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash
Write-Output "EXE: $appExe"
Write-Output "ZIP: $archive"
Write-Output "SHA256: $hash"
