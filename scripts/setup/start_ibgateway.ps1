# Launch the locally installed Interactive Brokers Gateway/TWS for manual login.
# (Credentials and 2FA are entered in the IBKR login window / IBKR KeySight device; Heimdall
# never needs your IBKR password for a host-installed Gateway -- the backend connects to the
# already-authenticated local API socket on port 4002 for paper trading.)
#
# Usage: powershell -ExecutionPolicy Bypass -File scripts\setup\start_ibgateway.ps1
$ErrorActionPreference = 'Stop'
$candidates = @(
  'C:\Jts\ibgateway\1045\ibgateway.exe',
  'C:\Jts\tws.exe'
) + (Get-ChildItem 'C:\Jts\ibgateway' -Directory -ErrorAction SilentlyContinue |
      Sort-Object Name -Descending |
      ForEach-Object { Join-Path $_.FullName 'ibgateway.exe' })
$exe = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $exe) {
  throw 'IB Gateway/TWS executable not found under C:\Jts. Install IB Gateway or use the Docker compose ibgateway service.'
}
Write-Host "Launching $exe"
Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe) | Out-Null
Write-Host 'Log in manually (paper account) in the IBKR window. Backend expects the paper API on 127.0.0.1:4002 (Settings/.env HEIMDALL_IBKR_PORT=4002).'
