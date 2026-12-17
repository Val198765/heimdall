# Start the Heimdall dev stack on Windows (backend on :8010, frontend on :3000).
# Usage (from PowerShell in the repo root):
#   powershell -ExecutionPolicy Bypass -File scripts\setup\start_heimdall.ps1
# Logs go to %TEMP%\heimdall-logs.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$logdir = Join-Path $env:TEMP 'heimdall-logs'
New-Item -ItemType Directory -Force -Path $logdir | Out-Null

# Backend (uvicorn) on 8010 -- matches frontend/.env.local's NEXT_PUBLIC_API_URL.
$backend = Start-Process -FilePath (Join-Path $root 'backend\.venv\Scripts\python.exe') `
  -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8010' `
  -WorkingDirectory (Join-Path $root 'backend') `
  -RedirectStandardOutput (Join-Path $logdir 'uvicorn.out.log') `
  -RedirectStandardError (Join-Path $logdir 'uvicorn.err.log') `
  -WindowStyle Hidden -PassThru

# Frontend (Next.js dev) on 3000.
$frontend = Start-Process -FilePath 'npm.cmd' `
  -ArgumentList 'run', 'dev', '--', '--hostname', '127.0.0.1', '--port', '3000' `
  -WorkingDirectory (Join-Path $root 'frontend') `
  -RedirectStandardOutput (Join-Path $logdir 'frontend.out.log') `
  -RedirectStandardError (Join-Path $logdir 'frontend.err.log') `
  -WindowStyle Hidden -PassThru

Write-Host "Backend PID:  $($backend.Id)  -> http://localhost:8010"
Write-Host "Frontend PID: $($frontend.Id) -> http://localhost:3000"
Write-Host "Logs: $logdir"
