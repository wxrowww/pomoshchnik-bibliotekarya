$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $projectRoot
& python -m PyInstaller --noconfirm --clean --onedir --console `
    --name FSEMBackend `
    --hidden-import worker_core `
    --hidden-import engineio.async_drivers.threading `
    --hidden-import socketio.async_drivers.threading `
    --distpath (Join-Path $PSScriptRoot 'build/backend') `
    --workpath (Join-Path $PSScriptRoot 'build/pywork') `
    --specpath (Join-Path $PSScriptRoot 'build') `
    (Join-Path $projectRoot 'web.py')
if ($LASTEXITCODE -ne 0) { throw 'Python backend build failed' }
