#Requires -Version 5.1
<#
.SYNOPSIS
    Installs MultiSpeakerMixer for the current user.

.DESCRIPTION
    1. Verifies Python >= 3.10 (pythonw.exe is used for windowless processes)
    2. Installs the single runtime dependency (Pillow, used by the OSD renderer)
    3. Creates config\devices.json from the example if you do not have one yet
    4. Checks that VB-Audio Matrix is installed (optional, prints the official download page)
    5. Creates a Start-menu shortcut "MultiSpeakerMixer Console"
    6. -RegisterStartup: registers two per-user logon tasks (OSD daemon + gain sync daemon)

    Nothing is installed machine-wide and no administrator rights are needed.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterStartup
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$RegisterStartup,
    [switch]$SkipDeps,
    [string]$Python = ""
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

function Resolve-Python {
    if ($Python) {
        if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }
        return (Resolve-Path -LiteralPath $Python).Path
    }
    $candidates = @(Get-Command python.exe -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch "WindowsApps" } |
        Select-Object -ExpandProperty Source)
    if ($candidates.Count -gt 0) { return $candidates[0] }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $p = (& $launcher.Source -3 -c "import sys; print(sys.executable)").Trim()
        if ($p) { return $p }
    }
    throw "Python 3.10+ was not found. Install it from https://www.python.org/downloads/windows/"
}

Write-Step "MultiSpeakerMixer installer (root: $Root)$(if ($DryRun) { ' [DRY RUN]' })"

# 1. Python
Write-Step "Checking Python"
$py = Resolve-Python
$ok = (& $py -c "import sys; print(int(sys.version_info >= (3, 10)))").Trim()
if ($ok -ne "1") { throw "Python 3.10 or newer is required ($py)" }
$pyw = Join-Path (Split-Path -Parent $py) "pythonw.exe"
if (-not (Test-Path -LiteralPath $pyw)) { $pyw = $py }
Write-Host "    python : $py"
Write-Host "    pythonw: $pyw"

# 2. Dependencies
if ($SkipDeps) {
    Write-Step "Skipping dependency install (-SkipDeps)"
} else {
    Write-Step "Installing runtime dependency (Pillow)"
    Invoke-Step "pip install --user -r requirements.txt" {
        & $py -m pip install --user --disable-pip-version-check -r (Join-Path $Root "requirements.txt")
        if ($LASTEXITCODE -ne 0) { throw "pip install failed ($LASTEXITCODE)" }
    }
}

# 3. Config
Write-Step "Preparing configuration"
$userCfg = Join-Path $Root "config\devices.json"
if (Test-Path -LiteralPath $userCfg) {
    Write-Host "    config\devices.json already exists - kept as is"
} else {
    Invoke-Step "copy config\devices.example.json -> config\devices.json" {
        Copy-Item -LiteralPath (Join-Path $Root "config\devices.example.json") -Destination $userCfg
    }
}
Invoke-Step "validate configuration" {
    Push-Location $Root
    try {
        & $py -c "from app import config; c = config.load_config(); print('    devices:', ', '.join(d.id for d in c.devices))"
        if ($LASTEXITCODE -ne 0) { throw "configuration is invalid" }
    } finally { Pop-Location }
}

# 4. VB-Audio Matrix (optional)
Write-Step "Checking VB-Audio Matrix (optional)"
$matrixDirs = @()
foreach ($base in @(${env:ProgramFiles(x86)}, $env:ProgramFiles)) {
    if ($base) { $matrixDirs += (Join-Path $base "VB\VBAudioMatrix"), (Join-Path $base "VB\Matrix") }
}
$matrixFound = $matrixDirs | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $matrixFound) {
    $uninstallKeys = @("HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                       "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall")
    $entry = Get-ChildItem $uninstallKeys -ErrorAction SilentlyContinue | Get-ItemProperty -ErrorAction SilentlyContinue |
        Where-Object { ($_.PSObject.Properties.Name -contains "DisplayName") -and $_.DisplayName -match "VB-Audio Matrix" } |
        Select-Object -First 1
    if ($entry) { $matrixFound = $entry.DisplayName + " (registered)" }
}
if (-not $matrixFound) {
    $proc = Get-Process -Name "VBAudioMatrix*" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($proc) { $matrixFound = "running process $($proc.ProcessName)" }
}
if ($matrixFound) {
    Write-Host "    found: $matrixFound"
} else {
    Write-Host "    not found. Hardware-volume features work without it; for zero-latency mixing" -ForegroundColor Yellow
    Write-Host "    install it from the official page: https://vb-audio.com/Matrix/" -ForegroundColor Yellow
}

# 5. Start-menu shortcut
Write-Step "Creating Start-menu shortcut"
$programs = [Environment]::GetFolderPath("Programs")
$lnkPath = Join-Path $programs "MultiSpeakerMixer Console.lnk"
Invoke-Step "shortcut -> $lnkPath" {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $pyw
    $lnk.Arguments = '"' + (Join-Path $Root "launch_console.py") + '"'
    $lnk.WorkingDirectory = $Root
    $lnk.Description = "MultiSpeakerMixer web console"
    $lnk.Save()
}

# 6. Logon tasks (optional)
if ($RegisterStartup) {
    Write-Step "Registering per-user logon tasks"
    $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $tasks = @(
        @{ Name = "$TaskPrefix-OSD";  Args = "-m app.fluent_volume_osd --daemon";           Desc = "Volume keys -> Matrix master gain + Fluent OSD" },
        @{ Name = "$TaskPrefix-Sync"; Args = "-m app.volume_sync --watch --boot-restart";  Desc = "Keep Matrix crosspoints in sync with MultiSpeakerMixer state" }
    )
    foreach ($t in $tasks) {
        Invoke-Step "Register-ScheduledTask $($t.Name)" {
            $action = New-ScheduledTaskAction -Execute $pyw -Argument $t.Args -WorkingDirectory $Root
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
            $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
            $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
            Register-ScheduledTask -TaskName $t.Name -Description $t.Desc -Action $action -Trigger $trigger `
                -Principal $principal -Settings $settings -Force | Out-Null
        }
    }
    Write-Host "    tasks start at next logon; start now with: Start-ScheduledTask -TaskName $TaskPrefix-OSD"
} else {
    Write-Step "Logon tasks not registered (pass -RegisterStartup to enable)"
}

Write-Step "Done. Open 'MultiSpeakerMixer Console' from the Start menu, or run: launch_console.cmd"
