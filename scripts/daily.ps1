# One installed implementation; existing workspace strategy/data assets are reused.
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$workspace = if ($env:QUANTQMT_WORKSPACE) { $env:QUANTQMT_WORKSPACE } else { 'E:/quantcode' }
$python = Join-Path $workspace '.venv-qmt/Scripts/python.exe'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Push-Location -LiteralPath $workspace
try {
    & $python -m quantqmt.cli @args
    $resultCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $resultCode
