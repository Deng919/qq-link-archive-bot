param([string]$Python = 'D:\CodexTools\python\Scripts\python.exe')
$ErrorActionPreference = 'Stop'
$buildRoot = 'D:\Cache\QQMessageRelay-20261105\package'
New-Item -ItemType Directory -Path $buildRoot -Force | Out-Null
Push-Location -LiteralPath $PSScriptRoot
try {
    & $Python -m PyInstaller --noconfirm --clean --windowed --onedir --name QQMessageRelay --paths src --collect-all aiohttp --collect-all certifi --workpath (Join-Path $buildRoot 'build') --specpath $buildRoot --distpath (Join-Path $PSScriptRoot 'dist') launch_desktop.pyw
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }
    Write-Output (Join-Path $PSScriptRoot 'dist\QQMessageRelay\QQMessageRelay.exe')
} finally { Pop-Location }
