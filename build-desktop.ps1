param([string]$Python = 'D:\CodexTools\python\Scripts\python.exe')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $releaseVersion = & $Python -c "import tomllib; from pathlib import Path; print(tomllib.loads(Path('pyproject.toml').read_text(encoding='utf-8'))['project']['version'])"
    if ($LASTEXITCODE -ne 0 -or $releaseVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid release version' }
    $buildRoot = Join-Path 'D:\Cache\QQMessageRelay-20261105\package' $releaseVersion
    $releaseDist = Join-Path (Join-Path $PSScriptRoot 'dist') $releaseVersion
    New-Item -ItemType Directory -Path $buildRoot -Force | Out-Null
    & $Python -m PyInstaller --noconfirm --clean --windowed --onedir --name QQMessageRelay --paths src --collect-all aiohttp --collect-all certifi --workpath (Join-Path $buildRoot 'build') --specpath $buildRoot --distpath $releaseDist launch_desktop.pyw
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }
    Write-Output (Join-Path $releaseDist 'QQMessageRelay\QQMessageRelay.exe')
} finally { Pop-Location }
