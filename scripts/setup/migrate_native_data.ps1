# Copy app-owned state from a native backend\data directory into the running Docker
# backend_data volume. No market-data cache is copied (there isn't one); only settings,
# strategy/portfolio/notebook libraries, blotters and the accounting/run SQLite databases.
#
# Usage (from PowerShell in the repo root):
#   powershell -ExecutionPolicy Bypass -File scripts\setup\migrate_native_data.ps1
# Optional: -Source <dir> (defaults to backend\data) and -NoRestart.
param(
    [string]$Source,
    [switch]$NoRestart
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Source) { $Source = Join-Path $root 'backend\data' }
$Source = (Resolve-Path $Source).Path

$docker = Get-Command docker -ErrorAction SilentlyContinue
if (-not $docker) { throw 'docker CLI not found. Start Docker Desktop first.' }
Set-Location $root

$files = @(
    'settings.json', 'strategies.json', 'portfolios.json', 'weighting_scripts.json',
    'notebooks.json', 'blotter.json', 'pending_actions.json', 'nav_history.json',
    'accounting.sqlite', 'accounting.sqlite-wal', 'accounting.sqlite-shm',
    'accounting_runs.sqlite', 'accounting_runs.sqlite-wal', 'accounting_runs.sqlite-shm',
    'mcp_audit.jsonl'
)

Write-Host 'Stopping backend container so SQLite files are quiescent...'
& docker compose stop backend | Out-Null

$copied = 0
foreach ($name in $files) {
    $src = Join-Path $Source $name
    if (Test-Path -LiteralPath $src) {
        & docker compose cp $src "backend:/app/data/$name"
        if ($LASTEXITCODE -ne 0) { throw "Failed to copy $name" }
        Write-Host "  copied $name"
        $copied++
    }
}
Write-Host "Copied $copied file(s) into the backend_data volume."

# `docker compose cp` writes files as root; the backend runs as uid/gid 1000 (heimdall), so
# SQLite databases must be writable by that user or run persistence fails read-only.
Write-Host 'Fixing ownership on /app/data (uid/gid 1000)...'
& docker compose run --rm --no-deps --user root --entrypoint chown backend -R 1000:1000 /app/data | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Failed to chown /app/data' }

if (-not $NoRestart) {
    Write-Host 'Starting backend...'
    & docker compose start backend | Out-Null
}
