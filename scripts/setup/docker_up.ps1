# Docker-first launcher for Heimdall on Windows:
#   1. ensure Docker Desktop is running
#   2. start the Windows-host NDU supervisor helper (for Start NDU from containers)
#   3. docker compose up --build (backend :8000, frontend :3000, IB Gateway paper, noVNC :6080)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
# Start NDU supervisor if not already listening on 38890
try {
  $null = Invoke-WebRequest -Uri 'http://127.0.0.1:38890/health' -TimeoutSec 2 -UseBasicParsing
} catch {
  $logdir = Join-Path $env:TEMP 'heimdall-logs'
  New-Item -ItemType Directory -Force -Path $logdir | Out-Null
  Start-Process -FilePath (Join-Path $root 'backend\.venv\Scripts\python.exe') `
    -ArgumentList (Join-Path $root 'scripts\setup\ndu_supervisor.py') `
    -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logdir 'ndu-supervisor.out.log') `
    -RedirectStandardError (Join-Path $logdir 'ndu-supervisor.err.log') | Out-Null
  Write-Host 'Started NDU supervisor on host :38890'
}
# Check Docker
$docker = Get-Command docker -ErrorAction SilentlyContinue
if (-not $docker) { throw 'docker CLI not found. Start Docker Desktop and enable WSL integration or run from PowerShell.' }
& docker version --format '{{.Server.Version}}' | Out-Null
Set-Location $root
Write-Host 'Starting Heimdall stack (backend :8000, frontend :3000, IB Gateway paper, noVNC :6080)...'
& docker compose up --build -d
Write-Host 'UI: http://localhost:3000  API: http://localhost:8000/api  noVNC: http://localhost:6080'
