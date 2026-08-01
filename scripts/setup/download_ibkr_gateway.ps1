<#
.SYNOPSIS
    Downloads the official IB Gateway (stable, standalone, 64-bit) Windows installer.

.DESCRIPTION
    Windows-only -- Heimdall's live-trading integration (backend/app/live/) only ever connects
    to IB Gateway/TWS's local paper-trading socket, so this script fetches the same official
    installer Interactive Brokers publishes on ibkr.com. It does NOT silently install anything:
    IB Gateway's installer is an interactive GUI wizard with no documented unattended/silent
    install flag, so this script only downloads the .exe and then opens it for you to click
    through -- same as downloading it from your browser, just scripted.

    No IBKR credentials are needed to download or install IB Gateway itself; you'll log in
    inside the Gateway application with your own account after installing.

.PARAMETER Force
    Re-download and re-launch the installer even if IB Gateway is already installed.

.NOTES
    Run from a Windows PowerShell prompt:
        .\scripts\setup\download_ibkr_gateway.ps1
#>

param(
    [switch]$Force
)

if ($env:OS -ne "Windows_NT") {
    Write-Error "This script only supports Windows -- IB Gateway itself is a Windows/macOS/Linux app, but this repo's automation targets Windows to match the Norgate Data Updater requirement."
    exit 1
}

$ErrorActionPreference = "Stop"

# Skip re-downloading if IB Gateway is already installed -- the default install location is
# C:\Jts\ibgateway\<version>\ibgateway.exe; check both the default drive and a custom -InstallDir.
$existingInstall = Get-ChildItem "C:\Jts\ibgateway" -Filter "ibgateway.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if ($existingInstall) {
    Write-Host "IB Gateway is already installed at:"
    Write-Host "  $($existingInstall.FullName)"
    Write-Host "Skipping download. Delete C:\Jts\ibgateway (or pass -Force) to reinstall/update."
    if (-not $Force) {
        exit 0
    }
}

$installerUrl = "https://download2.interactivebrokers.com/installers/ibgateway/latest-standalone/ibgateway-latest-standalone-windows-x64.exe"
$outDir = Join-Path $PSScriptRoot "..\..\installers"
$outFile = Join-Path $outDir "ibgateway-latest-standalone-windows-x64.exe"

New-Item -ItemType Directory -Force -Path $outDir | Out-Null

Write-Host "Downloading IB Gateway installer from:"
Write-Host "  $installerUrl"
Write-Host "to:"
Write-Host "  $outFile"

Invoke-WebRequest -Uri $installerUrl -OutFile $outFile -UseBasicParsing

Write-Host ""
Write-Host "Download complete. Launching the installer -- follow its setup wizard, then see"
Write-Host "backend/README.md's 'Optional: live paper trading (Interactive Brokers)' section for"
Write-Host "the API-socket configuration Heimdall expects (default port 4002, paper trading only)."
Start-Process -FilePath $outFile
