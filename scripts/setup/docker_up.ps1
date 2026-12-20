# Docker-first launcher for Heimdall on Windows.
#   1. ensure the Docker engine is ready (starting Docker Desktop if needed)
#   2. ensure the Windows-host NDU supervisor helper is healthy on :38890
#   3. run `docker compose up -d` (images are NOT rebuilt unless -Build is passed; with -Build,
#      `docker compose build --progress=plain` runs first with streamed output + heartbeat lines
#      and a generous timeout so you can watch progress)
#   4. wait (bounded) for backend/frontend/noVNC health and print a status summary
#
# Examples:
#   powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1 -Build -TimeoutSec 300
#   powershell -ExecutionPolicy Bypass -File scripts\setup\docker_up.ps1 -SkipNduSupervisor
[CmdletBinding()]
param(
  [switch]$Build,
  [int]$TimeoutSec = 240,
  [switch]$SkipNduSupervisor
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

if ($TimeoutSec -lt 1) { $TimeoutSec = 1 }

function Fail {
  param([string]$Message)
  Write-Host ''
  Write-Host ('ERROR: ' + $Message) -ForegroundColor Red
  exit 1
}

function ConvertTo-ArgString {
  param([string[]]$Arguments)
  if ($null -eq $Arguments -or $Arguments.Count -eq 0) { return '' }
  $parts = New-Object System.Collections.Generic.List[string]
  foreach ($arg in $Arguments) {
    if ($null -eq $arg) { $a = '' } else { $a = [string]$arg }
    if ($a.Length -eq 0) {
      $parts.Add('""')
      continue
    }
    if ($a -notmatch '[\s"]') {
      $parts.Add($a)
      continue
    }
    $escaped = $a -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    $parts.Add('"' + $escaped + '"')
  }
  return ([string]::Join(' ', $parts))
}

# Run a native executable with bounded wait and captured stdout/stderr (avoids hung commands).
function Invoke-Process {
  param(
    [Parameter(Mandatory = $true)][string]$FilePath,
    [string[]]$Arguments = @(),
    [int]$TimeoutMs = 10000,
    [string]$WorkingDirectory = $null
  )
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $FilePath
  $psi.UseShellExecute = $false
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.CreateNoWindow = $true
  if ($WorkingDirectory) { $psi.WorkingDirectory = $WorkingDirectory }
  $psi.Arguments = ConvertTo-ArgString -Arguments $Arguments

  $proc = New-Object System.Diagnostics.Process
  $proc.StartInfo = $psi
  try {
    [void]$proc.Start()
  } catch {
    return [pscustomobject]@{
      ExitCode = -1
      StdOut = ''
      StdErr = $_.Exception.Message
      TimedOut = $false
    }
  }

  $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
  $stderrTask = $proc.StandardError.ReadToEndAsync()
  $exited = $proc.WaitForExit($TimeoutMs)
  if (-not $exited) {
    try { $proc.Kill() } catch { }
    try { [void]$proc.WaitForExit(2000) } catch { }
    return [pscustomobject]@{
      ExitCode = -1
      StdOut = ''
      StdErr = ("timed out after {0}ms" -f $TimeoutMs)
      TimedOut = $true
    }
  }
  $proc.WaitForExit()
  $stdout = ''
  $stderr = ''
  try { $stdout = $stdoutTask.Result } catch { }
  try { $stderr = $stderrTask.Result } catch { }
  return [pscustomobject]@{
    ExitCode = $proc.ExitCode
    StdOut = $stdout
    StdErr = $stderr
    TimedOut = $false
  }
}

function Find-DockerCli {
  $cmd = Get-Command docker -ErrorAction SilentlyContinue
  if ($cmd) {
    if ($cmd.Source) { return $cmd.Source }
    if ($cmd.Path) { return $cmd.Path }
  }
  $candidates = @()
  if ($env:LOCALAPPDATA) {
    $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin\docker.exe')
    $candidates += (Join-Path $env:LOCALAPPDATA 'Docker\Docker\resources\bin\docker.exe')
  }
  if ($env:ProgramFiles) {
    $candidates += (Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin\docker.exe')
  }
  $candidates += 'C:\Program Files\Docker\Docker\resources\bin\docker.exe'
  $candidates += 'C:\Program Files (x86)\Docker\Docker\resources\bin\docker.exe'
  $candidates += 'C:\ProgramData\DockerDesktop\version-bin\docker.exe'
  foreach ($p in $candidates) {
    if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) { return $p }
  }
  return $null
}

function Find-DockerDesktop {
  $candidates = @()
  if ($env:LOCALAPPDATA) {
    $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\Docker Desktop.exe')
    $candidates += (Join-Path $env:LOCALAPPDATA 'Docker\Docker Desktop.exe')
  }
  if ($env:ProgramFiles) {
    $candidates += (Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe')
  }
  $candidates += 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
  $candidates += 'C:\Program Files (x86)\Docker\Docker\Docker Desktop.exe'
  foreach ($p in $candidates) {
    if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) { return $p }
  }
  return $null
}

function Get-DockerServerVersion {
  param([string]$DockerPath, [int]$TimeoutMs = 5000)
  $r = Invoke-Process -FilePath $DockerPath -Arguments @('version', '--format', '{{.Server.Version}}') -TimeoutMs $TimeoutMs
  if ($r.TimedOut) { return $null }
  if ($r.ExitCode -ne 0) { return $null }
  $v = ($r.StdOut | Out-String).Trim()
  if ([string]::IsNullOrWhiteSpace($v)) { return $null }
  return $v
}

function Test-Http {
  param([string]$Uri, [int]$TimeoutSec = 2)
  try {
    $resp = Invoke-WebRequest -Uri $Uri -TimeoutSec $TimeoutSec -UseBasicParsing -ErrorAction Stop
    if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) { return $true }
    return $false
  } catch {
    return $false
  }
}

function Test-NduSupervisor {
  try {
    $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:38890/health' -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
    if ($resp.StatusCode -ne 200) { return $false }
    $data = $resp.Content | ConvertFrom-Json
    if ($null -ne $data -and $data.ok -eq $true) { return $true }
    return $false
  } catch {
    return $false
  }
}

function Get-NduConnectedStatus {
  param([int]$TimeoutSec = 2)
  try {
    $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/api/data-status/ndu' -TimeoutSec $TimeoutSec -UseBasicParsing -ErrorAction Stop
    if ($resp.StatusCode -ne 200) { return $null }
    $data = $resp.Content | ConvertFrom-Json
    if ($null -eq $data) { return $null }
    $prop = $data.PSObject.Properties['ndu_connected']
    if ($null -eq $prop) { return $null }
    if ($prop.Value -eq $true) { return $true }
    return $false
  } catch {
    return $null
  }
}

function Get-LiveAccountStatus {
  param([int]$TimeoutSec = 4)
  try {
    $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/api/live/account' -TimeoutSec $TimeoutSec -UseBasicParsing -ErrorAction Stop
    if ($resp.StatusCode -ne 200) {
      return [pscustomobject]@{ Connected = $false; AccountId = $null }
    }
    $data = $resp.Content | ConvertFrom-Json
    $connected = $false
    if ($null -ne $data -and $data.connected -eq $true) { $connected = $true }
    $accountId = $null
    if ($null -ne $data -and $data.account_id) { $accountId = [string]$data.account_id }
    return [pscustomobject]@{ Connected = $connected; AccountId = $accountId }
  } catch {
    return [pscustomobject]@{ Connected = $false; AccountId = $null }
  }
}

function Get-ContainerStatusText {
  param([string]$DockerPath, [string]$WorkingDirectory)
  $r = Invoke-Process -FilePath $DockerPath `
    -Arguments @('compose', 'ps', '--format', '{{.Service}}|{{.State}}|{{.Status}}') `
    -TimeoutMs 10000 -WorkingDirectory $WorkingDirectory
  if ($r.TimedOut) { return 'unavailable (docker compose ps timed out)' }
  if ($r.ExitCode -ne 0) { return 'unavailable (docker compose ps failed)' }
  $text = ($r.StdOut | Out-String).Trim()
  if ([string]::IsNullOrWhiteSpace($text)) { return 'no containers reported' }
  $lines = New-Object System.Collections.Generic.List[string]
  foreach ($line in ($text -split "\r?\n")) {
    $t = $line.Trim()
    if (-not $t) { continue }
    $parts = $t -split '\|', 3
    if ($parts.Count -ge 3) {
      $lines.Add(("{0}={1} ({2})" -f $parts[0], $parts[1], $parts[2]))
    } else {
      $lines.Add($t)
    }
  }
  if ($lines.Count -eq 0) { return $text }
  return ($lines -join ', ')
}

function Format-UpDown {
  param([bool]$Ready)
  if ($Ready) { return 'up' }
  return 'down'
}

# Run a native executable while streaming stdout/stderr lines live to the console, with a
# periodic heartbeat when the process is quiet and a hard timeout.
function Invoke-StreamingProcess {
  param(
    [Parameter(Mandatory = $true)][string]$FilePath,
    [string[]]$Arguments = @(),
    [int]$TimeoutSec = 240,
    [string]$WorkingDirectory = $null,
    [string]$Label = 'command',
    [int]$HeartbeatSec = 15
  )
  if ($TimeoutSec -lt 1) { $TimeoutSec = 1 }
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $FilePath
  $psi.UseShellExecute = $false
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.CreateNoWindow = $true
  if ($WorkingDirectory) { $psi.WorkingDirectory = $WorkingDirectory }
  $psi.Arguments = ConvertTo-ArgString -Arguments $Arguments

  $proc = New-Object System.Diagnostics.Process
  $proc.StartInfo = $psi
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  try {
    [void]$proc.Start()
  } catch {
    return [pscustomobject]@{
      ExitCode = -1
      TimedOut = $false
      StartError = $_.Exception.Message
    }
  }

  $stdoutTask = $proc.StandardOutput.ReadLineAsync()
  $stderrTask = $proc.StandardError.ReadLineAsync()
  $stdoutDone = $false
  $stderrDone = $false
  $lastBeat = 0.0

  while (-not $stdoutDone -or -not $stderrDone) {
    $activity = $false
    if (-not $stdoutDone) {
      $completed = $false
      try { $completed = $stdoutTask.Wait(100) } catch { $completed = $true }
      if ($completed) {
        if ($stdoutTask.IsFaulted) {
          $stdoutDone = $true
        } else {
          $line = $stdoutTask.Result
          if ($null -eq $line) {
            $stdoutDone = $true
          } else {
            Write-Host $line
            $activity = $true
            $stdoutTask = $proc.StandardOutput.ReadLineAsync()
          }
        }
      }
    }
    if (-not $stderrDone) {
      $completed = $false
      try { $completed = $stderrTask.Wait(100) } catch { $completed = $true }
      if ($completed) {
        if ($stderrTask.IsFaulted) {
          $stderrDone = $true
        } else {
          $line = $stderrTask.Result
          if ($null -eq $line) {
            $stderrDone = $true
          } else {
            Write-Host $line -ForegroundColor DarkGray
            $activity = $true
            $stderrTask = $proc.StandardError.ReadLineAsync()
          }
        }
      }
    }

    $elapsed = $sw.Elapsed.TotalSeconds
    if ($elapsed -ge $TimeoutSec) {
      try { $proc.Kill() } catch { }
      try { [void]$proc.WaitForExit(2000) } catch { }
      return [pscustomobject]@{
        ExitCode = -1
        TimedOut = $true
        StartError = $null
      }
    }
    if ($activity) {
      $lastBeat = $elapsed
    } elseif (($elapsed - $lastBeat) -ge $HeartbeatSec) {
      Write-Host ("  ... {0} still running ({1}s elapsed, timeout {2}s)" -f $Label, [int]$elapsed, $TimeoutSec)
      $lastBeat = $elapsed
    }
  }

  try { $proc.WaitForExit() } catch { }
  $exitCode = -1
  try { $exitCode = $proc.ExitCode } catch { $exitCode = -1 }
  return [pscustomobject]@{
    ExitCode = $exitCode
    TimedOut = $false
    StartError = $null
  }
}

# --- 1. Docker CLI + engine ---------------------------------------------------------------
$docker = Find-DockerCli
if (-not $docker) {
  Fail ("Docker CLI not found. Install/start Docker Desktop (it normally installs docker.exe under '{0}\Programs\DockerDesktop\resources\bin') or add docker.exe to PATH, then rerun this script." -f $env:LOCALAPPDATA)
}

$dockerVersion = Get-DockerServerVersion -DockerPath $docker -TimeoutMs 5000
if (-not $dockerVersion) {
  $dockerDesktop = Find-DockerDesktop
  $desktopProcess = Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue
  if ($desktopProcess) {
    Write-Host 'Docker Desktop is running but the engine is not ready yet; waiting for it...'
  } else {
    if (-not $dockerDesktop) {
      Fail "Docker engine is not responding and Docker Desktop was not found in the usual locations. Start Docker Desktop (or your Docker engine) manually, wait until 'docker version' succeeds, then rerun this script."
    }
    try {
      Start-Process -FilePath $dockerDesktop | Out-Null
      Write-Host ('Started Docker Desktop: ' + $dockerDesktop)
    } catch {
      Fail ("Failed to start Docker Desktop ({0}): {1}. Start Docker Desktop manually and rerun this script." -f $dockerDesktop, $_.Exception.Message)
    }
  }

  Write-Host ("Waiting for Docker engine (timeout {0}s)..." -f $TimeoutSec)
  $wait = [System.Diagnostics.Stopwatch]::StartNew()
  $lastReport = 0
  while ($true) {
    $dockerVersion = Get-DockerServerVersion -DockerPath $docker -TimeoutMs 5000
    if ($dockerVersion) { break }
    $elapsed = [int]$wait.Elapsed.TotalSeconds
    if ($elapsed -ge $TimeoutSec) { break }
    if (($elapsed - $lastReport) -ge 10) {
      Write-Host ("  still waiting for Docker engine... ({0}s/{1}s)" -f $elapsed, $TimeoutSec)
      $lastReport = $elapsed
    }
    Start-Sleep -Seconds 2
  }
  if (-not $dockerVersion) {
    Fail ("Docker engine did not become ready within {0}s. Open Docker Desktop, make sure the engine is running ('docker version' succeeds), then rerun this script." -f $TimeoutSec)
  }
}
Write-Host ("Docker engine ready (server {0})." -f $dockerVersion)

# --- 2. Host NDU supervisor (:38890) ------------------------------------------------------
$supervisorHealthy = $false
if ($SkipNduSupervisor) {
  Write-Host 'NDU supervisor: skipped (-SkipNduSupervisor).'
} elseif (Test-NduSupervisor) {
  $supervisorHealthy = $true
  Write-Host 'NDU supervisor: already healthy on http://127.0.0.1:38890.'
} else {
  $python = Join-Path $root 'backend\.venv\Scripts\python.exe'
  $supervisorScript = Join-Path $root 'scripts\setup\ndu_supervisor.py'
  $logDir = Join-Path $env:TEMP 'heimdall-logs'
  if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    Write-Host ('WARNING: NDU supervisor not started - Python venv not found at ' + $python + '.') -ForegroundColor Yellow
  } elseif (-not (Test-Path -LiteralPath $supervisorScript -PathType Leaf)) {
    Write-Host ('WARNING: NDU supervisor not started - script not found at ' + $supervisorScript + '.') -ForegroundColor Yellow
  } else {
    $started = $null
    try {
      if (-not (Test-Path -LiteralPath $logDir)) {
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
      }
      $started = Start-Process -FilePath $python `
        -ArgumentList ('"' + $supervisorScript + '"') `
        -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir 'ndu-supervisor.out.log') `
        -RedirectStandardError (Join-Path $logDir 'ndu-supervisor.err.log') -PassThru
      Write-Host 'Started NDU supervisor on host :38890 (logs in %TEMP%\heimdall-logs).'

      Write-Host ("Waiting for NDU supervisor on :38890 (timeout {0}s)..." -f $TimeoutSec)
      $wait = [System.Diagnostics.Stopwatch]::StartNew()
      $lastReport = 0
      while ($true) {
        if (Test-NduSupervisor) {
          $supervisorHealthy = $true
          break
        }
        $exited = $false
        if ($null -ne $started) {
          try { $exited = $started.HasExited } catch { $exited = $false }
        }
        if ($exited) { break }
        $elapsed = [int]$wait.Elapsed.TotalSeconds
        if ($elapsed -ge $TimeoutSec) { break }
        if (($elapsed - $lastReport) -ge 10) {
          Write-Host ("  still waiting for NDU supervisor... ({0}s/{1}s)" -f $elapsed, $TimeoutSec)
          $lastReport = $elapsed
        }
        Start-Sleep -Milliseconds 500
      }
      if ($supervisorHealthy) {
        Write-Host 'NDU supervisor: healthy on http://127.0.0.1:38890.'
      } elseif ($null -ne $started -and $started.HasExited) {
        Write-Host ("WARNING: NDU supervisor process exited (code {0}); see {1}." -f $started.ExitCode, (Join-Path $logDir 'ndu-supervisor.err.log')) -ForegroundColor Yellow
      } else {
        Write-Host ("WARNING: NDU supervisor did not answer /health within {0}s; see {1}." -f $TimeoutSec, $logDir) -ForegroundColor Yellow
      }
    } catch {
      Write-Host ('WARNING: failed to start NDU supervisor: ' + $_.Exception.Message) -ForegroundColor Yellow
    }
  }
}

# --- 3. docker compose build / up -d ------------------------------------------------------
Set-Location -LiteralPath $root
if ($Build) {
  $buildTimeoutSec = [Math]::Max($TimeoutSec, 900)
  Write-Host ("Building images: docker compose build --progress=plain (streaming output, timeout {0}s)..." -f $buildTimeoutSec)
  $buildResult = Invoke-StreamingProcess -FilePath $docker `
    -Arguments @('compose', 'build', '--progress=plain') `
    -TimeoutSec $buildTimeoutSec -WorkingDirectory $root -Label 'docker compose build'
  if ($buildResult.StartError) {
    Fail ("Could not start docker compose build: {0}. Check Docker Desktop, then rerun this script." -f $buildResult.StartError)
  }
  if ($buildResult.TimedOut) {
    Fail ("docker compose build timed out after {0}s. Check Docker Desktop and run 'docker compose build' / 'docker compose ps' in {1}." -f $buildTimeoutSec, $root)
  }
  if ($buildResult.ExitCode -ne 0) {
    Fail ("docker compose build failed (exit code {0}). Fix the error shown above, then rerun this script." -f $buildResult.ExitCode)
  }
  Write-Host 'Image build completed.'
}

Write-Host 'Running docker compose up -d (streaming output)...'
$composeResult = Invoke-StreamingProcess -FilePath $docker -Arguments @('compose', 'up', '-d') `
  -TimeoutSec $TimeoutSec -WorkingDirectory $root -Label 'docker compose up -d'
if ($composeResult.StartError) {
  Fail ("Could not start docker compose up -d: {0}. Check Docker Desktop, then rerun this script." -f $composeResult.StartError)
}
if ($composeResult.TimedOut) {
  Fail ("docker compose up -d timed out after {0}s. Check Docker Desktop and run 'docker compose ps' / 'docker compose logs' in {1}." -f $TimeoutSec, $root)
}
if ($composeResult.ExitCode -ne 0) {
  Fail ("docker compose up -d failed (exit code {0}). Fix the error shown above, then rerun this script or run 'docker compose up -d' manually in {1} (use 'docker compose logs' for details)." -f $composeResult.ExitCode, $root)
}

# --- 4. Bounded health polling ------------------------------------------------------------
$backendHealthUrl = 'http://127.0.0.1:8000/api/health'
$frontendUrl = 'http://127.0.0.1:3000/'
$novncUrl = 'http://127.0.0.1:6080/'

$backendReady = $false
$frontendReady = $false
$novncReady = $false
$nduKnown = $false
$nduConnected = $false
$wait = [System.Diagnostics.Stopwatch]::StartNew()
$lastReport = -1
$allReadySince = -1.0
while ($true) {
  if (-not $backendReady) { $backendReady = Test-Http -Uri $backendHealthUrl -TimeoutSec 2 }
  if (-not $frontendReady) { $frontendReady = Test-Http -Uri $frontendUrl -TimeoutSec 2 }
  if (-not $novncReady) { $novncReady = Test-Http -Uri $novncUrl -TimeoutSec 2 }
  if ($backendReady -and -not $nduKnown) {
    $nduStatus = Get-NduConnectedStatus -TimeoutSec 2
    if ($null -ne $nduStatus) {
      $nduKnown = $true
      $nduConnected = [bool]$nduStatus
    }
  }

  $elapsed = $wait.Elapsed.TotalSeconds
  if ($backendReady -and $frontendReady -and $novncReady) {
    if ($nduKnown) { break }
    if ($allReadySince -lt 0) { $allReadySince = $elapsed }
    if (($elapsed - $allReadySince) -ge 5.0) { break }
  }
  if ($elapsed -ge $TimeoutSec) { break }
  $elapsedInt = [int]$elapsed
  if ($lastReport -lt 0 -or ($elapsedInt - $lastReport) -ge 10) {
    Write-Host ("Waiting for services... backend={0} frontend={1} noVNC={2} ({3}s/{4}s)" -f (Format-UpDown $backendReady), (Format-UpDown $frontendReady), (Format-UpDown $novncReady), $elapsedInt, $TimeoutSec)
    $lastReport = $elapsedInt
  }
  Start-Sleep -Milliseconds 1000
}

if (-not $SkipNduSupervisor) {
  $supervisorHealthy = Test-NduSupervisor
}

$live = [pscustomobject]@{ Connected = $false; AccountId = $null }
if ($backendReady) {
  $live = Get-LiveAccountStatus -TimeoutSec 4
}
$containersText = Get-ContainerStatusText -DockerPath $docker -WorkingDirectory $root

# --- 5. Concise final status --------------------------------------------------------------
Write-Host ''
Write-Host 'Heimdall stack status:'
Write-Host ("  Frontend:    http://localhost:3000/  [{0}]" -f (Format-UpDown $frontendReady))
Write-Host ("  Backend API: http://localhost:8000/api  [{0}]" -f (Format-UpDown $backendReady))
Write-Host ("  noVNC:       http://localhost:6080/  [{0}]" -f (Format-UpDown $novncReady))
if ($SkipNduSupervisor) {
  Write-Host '  Supervisor:  skipped (-SkipNduSupervisor)'
} elseif ($supervisorHealthy) {
  Write-Host '  Supervisor:  healthy (http://127.0.0.1:38890/health)'
} else {
  Write-Host '  Supervisor:  NOT healthy (http://127.0.0.1:38890/health)'
}
Write-Host ('  Containers:  ' + $containersText)
if (-not $nduKnown) {
  Write-Host '  NDU:         unknown'
} elseif ($nduConnected) {
  Write-Host '  NDU:         connected'
} else {
  Write-Host '  NDU:         not connected'
}
if ($live.Connected) {
  $accountPart = ''
  if ($live.AccountId) { $accountPart = ' (account ' + $live.AccountId + ')' }
  Write-Host ('  IBKR paper:  connected' + $accountPart)
} else {
  Write-Host '  IBKR paper:  not connected yet'
}

$hints = @()
if (-not $backendReady -or -not $frontendReady) {
  $hints += "Backend or frontend is not ready - check 'docker compose logs backend frontend' and rerun this script."
}
if (-not $novncReady) {
  $hints += "noVNC console is not ready yet - give it a few seconds or check 'docker compose logs novnc'."
}
if (-not $SkipNduSupervisor -and -not $supervisorHealthy) {
  $hints += ("NDU supervisor is not healthy - see '{0}' and rerun this script (or pass -SkipNduSupervisor)." -f (Join-Path (Join-Path $env:TEMP 'heimdall-logs') 'ndu-supervisor.err.log'))
}
if ($nduKnown -and -not $nduConnected) {
  $hints += 'NDU is not connected - open Norgate Data Updater or click "Start NDU" in the UI and wait a moment.'
}
if (-not $live.Connected) {
  if ($novncReady) {
    $hints += 'IBKR paper Gateway is not connected yet - open http://localhost:6080/ to accept a 2FA prompt if shown, or wait for IBC to finish logging in.'
  } else {
    $hints += "IBKR paper Gateway is not connected yet - wait for it to finish logging in, or check 'docker compose logs ibgateway'."
  }
}
if ($hints.Count -gt 0) {
  Write-Host ''
  Write-Host 'Next:'
  foreach ($h in $hints) {
    Write-Host ('  - ' + $h)
  }
}

$requiredOk = $backendReady -and $frontendReady
if (-not $SkipNduSupervisor -and -not $supervisorHealthy) { $requiredOk = $false }
if (-not $requiredOk) {
  Write-Host ''
  if (-not $backendReady -or -not $frontendReady) {
    Write-Host ("ERROR: Stack did not become ready within {0}s." -f $TimeoutSec) -ForegroundColor Red
  }
  if (-not $SkipNduSupervisor -and -not $supervisorHealthy) {
    Write-Host 'ERROR: NDU supervisor is not healthy.' -ForegroundColor Red
  }
  exit 1
}
exit 0
