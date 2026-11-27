@echo off
cd /d "%~dp0electron"
set ELECTRON_RUN_AS_NODE=
if not exist "node_modules\electron\dist\electron.exe" npm install --no-audit --no-fund
if errorlevel 1 exit /b 1
"node_modules\electron\dist\electron.exe" .
