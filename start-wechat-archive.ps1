param(
    [Parameter(Mandatory=$true)][string]$Config,
    [string]$Python = 'D:\CodexTools\python\Scripts\python.exe',
    [string]$LogDirectory = 'D:\Cache\QQWeChatBot\logs'
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) { throw 'Archive configuration not found' }
$previousPath = $env:PYTHONPATH
$previousUtf8 = $env:PYTHONUTF8
try {
    New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
    $env:PYTHONPATH = (Join-Path $PSScriptRoot 'src') + ';' + (Join-Path $PSScriptRoot 'deps')
    $env:PYTHONUTF8 = '1'
    $process = Start-Process -FilePath $Python -ArgumentList @('-m','qq_relay.wechat_native.archive','--config',('"'+$Config+'"'),'run') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDirectory 'wechat-archive.stdout.log') -RedirectStandardError (Join-Path $LogDirectory 'wechat-archive.stderr.log')
    Start-Sleep -Seconds 2
    if ($process.HasExited) { throw 'Archive stopped or is already running; check archive status and logs' }
    Write-Output ('Started local group archive, PID '+$process.Id)
} finally {
    $env:PYTHONPATH = $previousPath
    $env:PYTHONUTF8 = $previousUtf8
}
