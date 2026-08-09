<#
.SYNOPSIS
    Downloads the Norgate Data Updater (NDU) Windows installer.

.DESCRIPTION
    Windows-only -- the Norgate Data Updater itself only runs on Windows (see backend/README.md
    and root README.md's "Data & the Norgate cache" section), and `norgatedata` talks to it over
    local IPC. This script only downloads the installer; a paid, active Norgate Data subscription
    is still required to actually pull real price/index data through it after installing --
    downloading the installer itself needs no login, but using it does.

.PARAMETER Force
    Re-download and re-launch the installer even if the Norgate Data Updater is already installed.

.NOTES
    Run from a Windows PowerShell prompt:
        .\scripts\setup\download_norgate_data_updater.ps1
#>

param(
    [switch]$Force
)

if ($env:OS -ne "Windows_NT") {
    Write-Error "The Norgate Data Updater only runs on Windows -- see root README.md's 'Data & the Norgate cache' section."
    exit 1
}

$ErrorActionPreference = "Stop"

# Skip re-downloading if it's already installed -- checked via the registry uninstall entry.
# NDU registers per-user (HKCU), not machine-wide (HKLM) -- confirmed against a real install --
# so all three hives are checked, not just the HKLM ones a machine-wide installer would use.
$existingInstall = Get-ItemProperty `
    "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*", `
    "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*", `
    "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*" `
    -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -like "*Norgate Data Updater*" } |
    Select-Object -First 1
if ($existingInstall) {
    Write-Host "Norgate Data Updater is already installed:"
    Write-Host "  $($existingInstall.DisplayName) ($($existingInstall.InstallLocation))"
    Write-Host "Skipping download. Pass -Force to reinstall/update anyway."
    if (-not $Force) {
        exit 0
    }
}

# Version-pinned URL as provided by the repo owner -- check https://norgatedata.com/ for the
# current version if this installer is later superseded and this link stops resolving.
$installerUrl = "https://norgatedata.com/downloads/ndu.4.2.2.65.setup.exe"
$outDir = Join-Path $PSScriptRoot "..\..\installers"
$outFile = Join-Path $outDir "ndu.4.2.2.65.setup.exe"

New-Item -ItemType Directory -Force -Path $outDir | Out-Null

Write-Host "Downloading Norgate Data Updater installer from:"
Write-Host "  $installerUrl"
Write-Host "to:"
Write-Host "  $outFile"

Invoke-WebRequest -Uri $installerUrl -OutFile $outFile -UseBasicParsing

Write-Host ""
Write-Host "Download complete. Launching the installer -- after installing, you'll need to log in"
Write-Host "with your Norgate Data subscription to actually sync data. See root README.md's"
Write-Host "'Data & the Norgate cache' section for backend/scripts/sync_norgate_cache.py usage."
Start-Process -FilePath $outFile
