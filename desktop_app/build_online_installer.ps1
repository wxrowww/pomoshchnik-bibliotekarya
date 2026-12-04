param([string]$ReleaseTag = '')
$ErrorActionPreference = 'Stop'

$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$version = (Get-Content (Join-Path $PSScriptRoot 'electron/package.json') -Raw -Encoding UTF8 | ConvertFrom-Json).version
if (-not $ReleaseTag) { $ReleaseTag = "desktop-$version-production" }
if ($ReleaseTag -notmatch '^[A-Za-z0-9._-]+$') { throw 'Invalid release tag' }

$fullInstaller = Join-Path $root "data/releases/desktop/Pomoshchnik-bibliotekarya-Setup-$version.exe"
if (-not (Test-Path -LiteralPath $fullInstaller)) { throw "Full installer missing: $fullInstaller" }
$hash = (Get-FileHash -LiteralPath $fullInstaller -Algorithm SHA256).Hash.ToLowerInvariant()
$template = Get-Content (Join-Path $PSScriptRoot 'online_installer/Program.cs.template') -Raw -Encoding UTF8
$source = $template.Replace('__VERSION__', $version).Replace('__TAG__', $ReleaseTag).Replace('__SHA256__', $hash)

$buildDir = Join-Path $PSScriptRoot 'build/online-installer'
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
$sourceFile = Join-Path $buildDir 'Program.cs'
[System.IO.File]::WriteAllText($sourceFile, $source, (New-Object System.Text.UTF8Encoding($false)))
$output = Join-Path $root "data/releases/desktop/Pomoshchnik-bibliotekarya-Online-Setup-$version.exe"
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework/v4.0.30319/csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw 'Windows .NET Framework C# compiler not found' }
$icon = Join-Path $PSScriptRoot 'electron/app.ico'

& $compiler /nologo /target:winexe /codepage:65001 "/out:$output" "/win32icon:$icon" /reference:System.dll /reference:System.Drawing.dll /reference:System.Windows.Forms.dll $sourceFile
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $output)) { throw 'Online installer build failed' }
Write-Output "ONLINE_INSTALLER: $output"
Write-Output "SIZE: $((Get-Item -LiteralPath $output).Length) bytes"
Write-Output "INSTALLER_SHA256: $hash"
