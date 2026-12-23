<#
  Makes this Windows PC the always-on JARVIS hub. Run it from the Jarvis folder, with Jarvis closed:

      powershell -ExecutionPolicy Bypass -File hub-setup.ps1

  Windows asks for permission once. What it does:
    1. Connects this PC to your shared memory and settings, if it isn't yet (asks for your passphrase).
    2. Installs the optional voice parts: wake word, local speech recognition, voice recognition.
    3. Switches hub mode on and starts Jarvis when you sign in.
    4. Sleep and hibernate: never, while plugged in. The screen still turns off.
    5. Lets your phone and laptop reach Jarvis: firewall ports 8000 and 8001, and Tailscale counts
       as a private network and stays connected when nobody is signed in.
    6. A scheduled task that starts Jarvis again if it stops (core\watchdog.py), and one that tells
       your phone when Windows has restarted and nobody has signed in.
  Then it checks each of these and prints what is left. Running it again is safe.

      -Undo      hub mode off, no start at sign-in, no restart task, no firewall rules, and
                 Windows' usual 30 minutes until sleep
      -NoVoice   skip step 2
      -NoSync    skip step 1
#>
param(
    [switch]$Undo,
    [switch]$NoVoice,
    [switch]$NoSync,
    [switch]$AdminPart,          # used by the script itself, in the window that asks for permission
    [string]$ForUser = ""
)

$ErrorActionPreference = "Continue"
$Dir  = $PSScriptRoot
$Task = "JARVIS hub watchdog"                        # core\hub_check.py looks for this name
$Waiting = "JARVIS hub waiting for sign-in"
$Run  = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$Ports = @(8000, 8001)
$Log  = Join-Path $Dir "logs\hub-setup.log"

function Say($t)  { Write-Host "`n>> $t" -ForegroundColor Cyan }
function Good($t) { Write-Host "   OK    $t" -ForegroundColor Green }
function Bad($t)  { Write-Host "   TODO  $t" -ForegroundColor Yellow }

function Find-Python {
    # The installer's private environment first, then the Python that ran setup.py.
    foreach ($p in @("$Dir\.venv\Scripts\python.exe", "$Dir\venv\Scripts\python.exe")) {
        if (Test-Path $p) { return $p }
    }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $p = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $p) { return "$p".Trim() }
    }
    $c = Get-Command python -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    return $null
}

function Find-Tailscale {
    $c = Get-Command tailscale -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $p = "$env:ProgramFiles\Tailscale\tailscale.exe"
    if (Test-Path $p) { return $p }
    return $null
}

$python = Find-Python
if (-not $python) {
    Write-Host "X  Python was not found. Run install-windows.ps1 first." -ForegroundColor Red
    exit 1
}
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }

# == The part that needs permission ===========================================
if ($AdminPart) {
    New-Item -ItemType Directory -Force -Path (Split-Path $Log) | Out-Null
    Start-Transcript -Path $Log -Force | Out-Null
    foreach ($port in $Ports) {
        # The same rule names dashboard\server.py uses, so neither adds a second one.
        $name = "JARVIS Dashboard Port $port"
        Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        if (-not $Undo) {
            New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol TCP `
                -LocalPort $port -Action Allow -Profile Any | Out-Null
        }
    }
    if ($Undo) {
        Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $Waiting -Confirm:$false -ErrorAction SilentlyContinue
        powercfg /change standby-timeout-ac 30
    } else {
        powercfg /change standby-timeout-ac 0
        powercfg /change hibernate-timeout-ac 0
        Get-NetConnectionProfile -InterfaceAlias "Tailscale*" -ErrorAction SilentlyContinue |
            Set-NetConnectionProfile -NetworkCategory Private
        $ts = Find-Tailscale
        if ($ts) { & $ts set --unattended=true }

        $action = New-ScheduledTaskAction -Execute $pythonw `
            -Argument "`"$Dir\core\watchdog.py`" check" -WorkingDirectory $Dir
        $triggers = @(
            (New-ScheduledTaskTrigger -AtLogOn -User $ForUser),
            (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
                -RepetitionInterval (New-TimeSpan -Minutes 5))
        )
        $who = New-ScheduledTaskPrincipal -UserId $ForUser -LogonType Interactive -RunLevel Limited
        # Priority 5 is normal; a task's default, 7, is below normal and makes speech stutter.
        $how = New-ScheduledTaskSettingsSet -Priority 5 -MultipleInstances IgnoreNew -StartWhenAvailable `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
        Register-ScheduledTask -TaskName $Task -Action $action -Trigger $triggers -Principal $who `
            -Settings $how -Description "Starts Jarvis again if it stops (hub mode)." -Force | Out-Null

        # Before anyone signs in. S4U runs it as you without storing a password; it only sends the alert.
        $action = New-ScheduledTaskAction -Execute $pythonw `
            -Argument "`"$Dir\core\watchdog.py`" waiting" -WorkingDirectory $Dir
        $who = New-ScheduledTaskPrincipal -UserId $ForUser -LogonType S4U -RunLevel Limited
        $how = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
        Register-ScheduledTask -TaskName $Waiting -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) `
            -Principal $who -Settings $how -Force `
            -Description "Tells your phone when the hub restarted and nobody has signed in." | Out-Null
    }
    Stop-Transcript | Out-Null
    exit 0
}

# == Your part ================================================================
Push-Location $Dir
try {
    $told = $false
    while ($true) {
        & $python -c "import sys; from core import single; sys.exit(3 if single.running() else 0)"
        if ($LASTEXITCODE -ne 3) { break }
        if (-not $told) {
            Write-Host "Jarvis is running. Right-click its icon next to the clock and choose Quit. This carries on by itself." -ForegroundColor Yellow
            $told = $true
        }
        Start-Sleep -Seconds 2
    }

    if ($Undo) {
        Say "Switching the hub off"
        & $python -m core.hub_role off
        Remove-ItemProperty -Path $Run -Name "JARVIS_AI" -ErrorAction SilentlyContinue
    } else {
        if (-not $NoSync) {
            Say "Shared memory and settings"
            $status = (& $python jarvis_sync.py status) -join "`n"
            if ($status -match "sync is off") {
                Write-Host "   Use the SAME passphrase as on your laptop. Your keys come with it."
                $origin = "$(git -C $Dir remote get-url origin)".Trim()
                & $python jarvis_sync.py connect $origin --allow-public
                if ($LASTEXITCODE -ne 0) { Bad "not connected; run this script again to retry" }
            } else {
                & $python jarvis_sync.py now
                if ($LASTEXITCODE -eq 0) { Good "connected" }
                else { Bad "connected, but the last sync did not work (the line above says why)" }
            }
        }
        if (-not $NoVoice) {
            Say "Voice parts (a few minutes the first time)"
            foreach ($pkg in @("openwakeword", "faster-whisper", "sherpa-onnx")) {
                & $python -m pip install --quiet --disable-pip-version-check $pkg
                if ($LASTEXITCODE -eq 0) { Good $pkg } else { Bad "$pkg did not install; Jarvis works without it" }
            }
        }
        Say "Hub mode and start at sign-in"
        & $python -m core.hub_role on
        if (-not (Test-Path $Run)) { New-Item -Path $Run -Force | Out-Null }
        Set-ItemProperty -Path $Run -Name "JARVIS_AI" -Value "`"$pythonw`" `"$Dir\main.py`""
    }

    Say "Windows settings (say Yes when Windows asks)"
    $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -AdminPart -ForUser `"$me`""
    if ($Undo) { $argList += " -Undo" }
    try {
        Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList $argList -ErrorAction Stop
    } catch {
        Bad "permission was not given, so power, firewall and the restart task are unchanged"
    }

    if ($Undo) {
        Write-Host "`nThis PC is no longer the hub." -ForegroundColor Green
        exit 0
    }

    Say "Checking"
    foreach ($port in $Ports) {
        if (Get-NetFirewallRule -DisplayName "JARVIS Dashboard Port $port" -ErrorAction SilentlyContinue) {
            Good "firewall lets port $port in"
        } else { Bad "no firewall rule for port $port (details: $Log)" }
    }
    Start-Process $pythonw -ArgumentList "`"$Dir\main.py`"" -WorkingDirectory $Dir
    Start-Sleep -Seconds 3
    Start-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 6
    & $python -m core.hub_check
    Write-Host "`nJarvis is starting now, and from here on it starts by itself when you sign in."
} finally {
    Pop-Location
}
