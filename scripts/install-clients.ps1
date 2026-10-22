$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv/Scripts/python.exe'
$mainPath = Join-Path $projectRoot 'main.py'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Create the local .venv first' }
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$codexConfig = Join-Path $env:USERPROFILE '.codex/config.toml'
$claudeConfig = Join-Path $env:USERPROFILE '.claude.json'
foreach ($configuration in @($codexConfig, $claudeConfig)) {
    if (Test-Path -LiteralPath $configuration) {
        Copy-Item -LiteralPath $configuration -Destination ($configuration + '.quant-qmt-backup-' + $timestamp)
    }
}
& codex mcp add quant-qmt --env PYTHONUTF8=1 --env PYTHONIOENCODING=utf-8 -- $pythonPath $mainPath --transport stdio
if ($LASTEXITCODE -ne 0) { throw 'Codex MCP registration failed' }
& claude mcp add --scope user --transport stdio quant-qmt --env PYTHONUTF8=1 --env PYTHONIOENCODING=utf-8 -- $pythonPath $mainPath --transport stdio
if ($LASTEXITCODE -ne 0) { throw 'Claude MCP registration failed; an existing server may already use this name' }
Write-Output 'Registered quant-qmt for Codex and Claude. Restart their VS Code sessions to load the tools.'
