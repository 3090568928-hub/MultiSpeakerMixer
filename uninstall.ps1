#Requires -Version 5.1
<#
.SYNOPSIS
    Removes MultiSpeakerMixer logon tasks, shortcut and (optionally) user data.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -DryRun
    powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -PurgeData -RemoveUserConfig
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$PurgeData,
    [switch]$RemoveUserConfig
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$TaskPrefix = "MultiSpeakerMixer"

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

function Invoke-Step([string]$Description, [scriptblock]$Action) {
    if ($DryRun) {
        Write-Host "    [dry-run] $Description" -ForegroundColor DarkGray
        return
    }
    Write-Host "    $Description"
    & $Action
}

Write-Step "MultiSpeakerMixer uninstaller$(if ($DryRun) { ' [DRY RUN]' })"

Write-Step "Logon tasks"
foreach ($name in @("$TaskPrefix-OSD", "$TaskPrefix-Sync")) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($task) {
        Invoke-Step "Unregister-ScheduledTask $name" {
            Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
        }
    } else {
        Write-Host "    $name not registered"
    }
}

Write-Step "Running MultiSpeakerMixer processes"
$procs = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -match "app\.(fluent_volume_osd|volume_sync|console_server)|launch_console\.py" })
if ($procs.Count -eq 0) { Write-Host "    none running" }
foreach ($p in $procs) {
    Invoke-Step "stop PID $($p.ProcessId)" { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
}

Write-Step "Start-menu shortcut"
$lnkPath = Join-Path ([Environment]::GetFolderPath("Programs")) "MultiSpeakerMixer Console.lnk"
if (Test-Path -LiteralPath $lnkPath) {
    Invoke-Step "remove $lnkPath" { Remove-Item -LiteralPath $lnkPath -Force }
} else {
    Write-Host "    no shortcut"
}

if ($PurgeData) {
    Write-Step "User data"
    $base = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME "AppData\Local" }
    $dataDir = Join-Path $base "MultiSpeakerMixer"
    if (Test-Path -LiteralPath $dataDir) {
        Invoke-Step "remove $dataDir" { Remove-Item -LiteralPath $dataDir -Recurse -Force }
    } else {
        Write-Host "    no data directory"
    }
}

if ($RemoveUserConfig) {
    Write-Step "User configuration"
    foreach ($f in @("config\devices.json", "config\profiles.json")) {
        $p = Join-Path $Root $f
        if (Test-Path -LiteralPath $p) { Invoke-Step "remove $f" { Remove-Item -LiteralPath $p -Force } }
    }
}

Write-Step "Done. The repository folder itself was left untouched."
