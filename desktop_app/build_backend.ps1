$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $projectRoot
$mainWeb = Join-Path $projectRoot 'web (1).py'
if (-not (Test-Path $mainWeb)) { throw 'Основной код web (1).py не найден' }
& python -m PyInstaller --noconfirm --clean --onedir --console `
    --name FSEMBackend `
    --hidden-import worker_core `
    --hidden-import engineio.async_drivers.threading `
    --distpath (Join-Path $PSScriptRoot 'build/backend') `
    --workpath (Join-Path $PSScriptRoot 'build/pywork') `
    --specpath (Join-Path $PSScriptRoot 'build') `
    $mainWeb
if ($LASTEXITCODE -ne 0) { throw 'Python backend build failed' }
