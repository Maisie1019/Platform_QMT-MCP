$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$workspace = if ($env:QUANTQMT_WORKSPACE) { $env:QUANTQMT_WORKSPACE } else { 'E:/quantcode' }
$python = Join-Path $workspace '.venv-qmt/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    & uv venv --python 3.12 (Join-Path $workspace '.venv-qmt')
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create the daily research environment' }
    & uv pip sync --python $python (Join-Path $project 'requirements.daily.lock.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Daily research dependency installation failed' }
}
& uv pip install --python $python --no-deps --editable $project
if ($LASTEXITCODE -ne 0) { throw 'quantqmt-core installation failed' }
& $python -c 'import quantqmt; print(quantqmt.__file__)'
& $python (Join-Path $project 'scripts/link_workspace.py') --workspace $workspace --apply
if ($LASTEXITCODE -ne 0) { throw 'Workspace compatibility linking failed' }
