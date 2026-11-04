param(
    [string]$Python = 'D:\CodexTools\python\Scripts\python.exe',
    [switch]$Pair,
    [switch]$Doctor
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Python)) { throw 'Python not found. Set -Python to a Python 3.11+ executable.' }
$previousPath = $env:PYTHONPATH
$previousUtf8 = $env:PYTHONUTF8
$previousApp = $env:QQ_BOT_APP_ID
$previousSecret = $env:QQ_BOT_APP_SECRET
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:PYTHONPATH = (Join-Path $PSScriptRoot 'src')
    $env:PYTHONUTF8 = '1'
    if ($Doctor) {
        & $Python -m qq_link_archive doctor
    } else {
        if (-not $env:QQ_BOT_APP_ID) { $env:QQ_BOT_APP_ID = Read-Host 'QQ bot AppID' }
        if (-not $env:QQ_BOT_APP_SECRET) {
            $secureSecret = Read-Host 'AppSecret (hidden input)' -AsSecureString
            $secretPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureSecret)
            try { $env:QQ_BOT_APP_SECRET = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($secretPointer) }
            finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($secretPointer) }
        }
        if ($Pair) { & $Python -m qq_link_archive run --pair }
        else { & $Python -m qq_link_archive run }
    }
    $resultCode = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $previousPath
    $env:PYTHONUTF8 = $previousUtf8
    $env:QQ_BOT_APP_ID = $previousApp
    $env:QQ_BOT_APP_SECRET = $previousSecret
    Pop-Location
}
exit $resultCode
