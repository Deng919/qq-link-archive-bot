param([string]$Python = 'D:\CodexTools\python\Scripts\python.exe')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $chatVersion = & $Python -c "import sys; sys.path.insert(0,'src'); from qq_chat import __version__; print(__version__)"
    if ($LASTEXITCODE -ne 0 -or $chatVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid chat version' }
    $chatBuildRoot = Join-Path 'D:\Cache\QQChatModule-20261105\package' $chatVersion
    $chatDist = Join-Path (Join-Path $PSScriptRoot 'dist') "chat-$chatVersion"
    New-Item -ItemType Directory -Path $chatBuildRoot -Force | Out-Null
    & $Python -m PyInstaller --noconfirm --clean --windowed --onedir --name QQCockpitChat --paths src --collect-all certifi --workpath (Join-Path $chatBuildRoot 'build') --specpath $chatBuildRoot --distpath $chatDist launch_chat_desktop.pyw
    if ($LASTEXITCODE -ne 0) { throw 'Chat desktop build failed' }
    Write-Output (Join-Path $chatDist 'QQCockpitChat\QQCockpitChat.exe')
} finally { Pop-Location }
