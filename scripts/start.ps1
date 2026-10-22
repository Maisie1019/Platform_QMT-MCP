param([string]$Transport = 'stdio', [switch]$Doctor, [switch]$Offline)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Create .venv and install requirements first; see README.md' }
$serverArguments = @((Join-Path $projectRoot 'main.py'))
if ($Doctor) {
    $serverArguments += '--doctor'
    if ($Offline) { $serverArguments += '--offline' }
} else {
    $serverArguments += @('--transport', $Transport)
}
& $pythonPath @serverArguments
exit $LASTEXITCODE
