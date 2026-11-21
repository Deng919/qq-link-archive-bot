param(
    [Parameter(Mandatory=$true)][string]$BridgeConfig,
    [Parameter(Mandatory=$true)][string]$RelayConfig,
    [Parameter(Mandatory=$true)][string]$ChatConfig,
    [string]$Python = 'D:\CodexTools\python\Scripts\python.exe',
    [string]$LogDirectory = 'D:\Cache\QQWeChatBot\logs'
)
$ErrorActionPreference = 'Stop'
$previousPath = $env:PYTHONPATH
$previousUtf8 = $env:PYTHONUTF8
try {
    foreach ($configPath in @($BridgeConfig,$RelayConfig,$ChatConfig)) {
        if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) { throw 'Configuration file not found' }
    }
    New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
    $env:PYTHONPATH = (Join-Path $PSScriptRoot 'src') + ';' + (Join-Path $PSScriptRoot 'deps')
    $env:PYTHONUTF8 = '1'
    $healthCode = @'
import json,sys,httpx
from pathlib import Path
from qq_relay.preferences import load_preferences,_protect
try:
    if sys.argv[1]=='native':
        c=json.loads(Path(sys.argv[2]).read_text(encoding='utf-8'))
        key=_protect((Path(c['data_dir'])/'bridge-key.dpapi').read_bytes(),True).decode('ascii')
        url='http://127.0.0.1:'+str(c.get('port',17861))
    else:
        c,_=load_preferences(sys.argv[2],require_api_key=True)
        key=c.api_key;url='http://127.0.0.1:'+str(c.port)
    r=httpx.get(url+'/v1/status',headers={'Authorization':'Bearer '+key},trust_env=False,timeout=2)
    r.raise_for_status()
    s=r.json()
    if sys.argv[1]=='native' and not s.get('online'): sys.exit(1)
except Exception: sys.exit(1)
'@
    function Test-Api([string]$kind,[string]$configPath) {
        & $Python -c $healthCode $kind $configPath 2>$null
        return $LASTEXITCODE -eq 0
    }
    function Start-Module([string]$name,[string]$module,[string]$configPath,[string]$verb) {
        $moduleArgs = @('-m',$module,'--config',('"'+$configPath+'"'))
        if ($verb) { $moduleArgs += $verb }
        return Start-Process -FilePath $Python -ArgumentList $moduleArgs -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDirectory ($name+'.stdout.log')) -RedirectStandardError (Join-Path $LogDirectory ($name+'.stderr.log'))
    }
    function Wait-Api([string]$kind,[string]$configPath,$process) {
        for ($attempt=0; $attempt -lt 30; $attempt++) {
            if (Test-Api $kind $configPath) { return }
            if ($process.HasExited) { throw ('Service stopped: '+$kind) }
            Start-Sleep -Milliseconds 500
        }
        throw ('Service startup timed out: '+$kind)
    }
    if (-not (Test-Api 'native' $BridgeConfig)) {
        $bridgeProcess=Start-Module 'wechat' 'qq_relay.wechat_native.server' $BridgeConfig ''
        Wait-Api 'native' $BridgeConfig $bridgeProcess
    }
    if (-not (Test-Api 'relay' $RelayConfig)) {
        $relayProcess=Start-Module 'relay' 'qq_relay' $RelayConfig 'run'
        Wait-Api 'relay' $RelayConfig $relayProcess
    }
    $chatProcess=Start-Module 'chat' 'qq_chat' $ChatConfig 'run'
    Start-Sleep -Seconds 2
    if ($chatProcess.HasExited) { throw 'Chat startup failed or another chat instance is already running; check logs' }
    Write-Output ('Started unified chat. Logs: '+$LogDirectory)
} finally {
    $env:PYTHONPATH=$previousPath
    $env:PYTHONUTF8=$previousUtf8
}
