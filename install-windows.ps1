<#
  JARVIS for Windows 10/11: install it, update it, or repair it. One command for all three.

  Quit Jarvis if it is running, open PowerShell (not as administrator) and paste:

      irm https://raw.githubusercontent.com/Yugam2508/Mark-LVII/main/install-windows.ps1 | iex

  On a new PC it installs Git and Python 3.12 if they are missing, downloads JARVIS to
  %USERPROFILE%\Jarvis, installs its packages in a private Python environment (.venv) and puts
  a shortcut on the desktop. It asks everything at the start, then runs by itself.

  On a PC that already has JARVIS it updates the code and the packages, however old they are,
  and syncs. An install made without .venv keeps the Python it has. Settings, keys and memory
  are files git does not track, so they stay. Code you changed yourself is set aside, not lost.
  If the new version can't be installed or doesn't start, the old one is put back as it was.

  From a downloaded copy it takes options:
      powershell -ExecutionPolicy Bypass -File install-windows.ps1 -Dir D:\Jarvis

      -WithTailscale   install Tailscale without asking
      -Join            this PC should get memory, settings and keys from your other PC
      -Hub             this is the PC that stays on: run hub-setup.ps1 at the end
      -Yes             ask nothing; every question gets its usual answer
      -CodeOnly        update the code and stop: no packages, no shortcut

  Keep this file plain ASCII: Windows PowerShell 5.1 misreads anything else.
#>
param(
    [string]$Repo = "https://github.com/Yugam2508/Mark-LVII.git",
    [string]$Branch = "main",
    [string]$Dir = "$env:USERPROFILE\Jarvis",
    [switch]$WithTailscale,
    [switch]$Join,
    [switch]$Hub,
    [switch]$Yes,
    [switch]$CodeOnly
)

# Everything runs inside this block, so under "irm | iex" none of its settings are left behind in
# your PowerShell window.
& {
$ErrorActionPreference = "Stop"

function Say($text)  { Write-Host "`n>> $text" -ForegroundColor Cyan }
function Note($text) { Write-Host "   $text" }
# throw, not exit: under "irm ... | iex" an exit would close the PowerShell window.
function Fail($text) { Write-Host "`nX  $text" -ForegroundColor Red; throw "JARVIS install stopped. Nothing of yours was deleted; run the same command again when that is fixed." }

function Ask($question, [bool]$default) {
    if ($Yes) { return $default }
    $hint = if ($default) { "Y/n" } else { "y/N" }
    $answer = Read-Host "   $question ($hint)"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $default }
    return $answer -match '^\s*(y|yes)\s*$'
}

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

function Install-WithWinget($id, $name, $site) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "$name is missing and Windows' own installer (winget) is not available. Install $name from $site, open a new PowerShell window and run this again."
    }
    Say "Installing $name"
    winget install --id $id -e --silent --accept-source-agreements --accept-package-agreements | Out-Host
    # winget reports "already installed" (0x8A150061) and "no newer version" (0x8A15002B)
    # as errors. Both mean the program is there, which is all this script needs.
    $alreadyThere = @(-1978335135, -1978335189)
    if ($LASTEXITCODE -ne 0 -and $alreadyThere -notcontains $LASTEXITCODE) {
        Fail "Installing $name failed (winget exit code $LASTEXITCODE). You can also install it from $site and run this again."
    }
    Refresh-Path
}

# Runs a program and returns its first line of output, or $null when it fails. Windows PowerShell
# 5.1 turns a redirected error line into a stop under "Stop", so this part runs under "Continue".
function Quiet([string]$exe, [string[]]$arguments) {
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        $out = & $exe @arguments 2>$null
        if ($LASTEXITCODE -eq 0) { return "$(@($out)[0])".Trim() }
    } catch { } finally { $ErrorActionPreference = $old }
    return $null
}

function Find-Python312 {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $p = Quiet "py" @("-3.12", "-c", "import sys; print(sys.executable)")
        if ($p) { return $p }
    }
    $default = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    if ($env:LOCALAPPDATA -and (Test-Path $default)) { return $default }
    return $null
}

# The Python an older install already uses, recognised by Jarvis's own packages being in it.
function Find-JarvisPython {
    $venv = Join-Path $Dir ".venv\Scripts\python.exe"
    if ((Test-Path $venv) -and (Quiet $venv @("-c", "print(1)"))) { return $venv }
    $found = @()
    $p312 = Find-Python312
    if ($p312) { $found += $p312 }
    foreach ($c in @(Get-Command python -All -ErrorAction SilentlyContinue)) { if ($c.Source) { $found += $c.Source } }
    foreach ($p in $found) {
        $ok = Quiet $p @("-c", "import sys, importlib.util as u; print(int(sys.version_info[:2] >= (3, 11) and all(u.find_spec(m) for m in ('PyQt6', 'sounddevice', 'psutil'))))")
        if ($ok -eq "1") { return $p }
    }
    return $null
}

function Get-RunningJarvis {
    # Windows can't replace files of a running program, and an open Jarvis would keep the old code.
    if (-not (Get-Command Get-CimInstance -ErrorAction SilentlyContinue)) { return @() }
    $main = [regex]::Escape((Join-Path $Dir "main.py"))
    return @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match $main })
}

function Get-Mark {
    $f = Join-Path $Dir "core/edition.py"
    if (-not (Test-Path $f)) { return 0 }
    $m = Select-String -Path $f -Pattern '^MARK_NUMBER\s*=\s*(\d+)' | Select-Object -First 1
    if ($m) { return [int]$m.Matches[0].Groups[1].Value }
    return 0
}

function Find-Tailscale {
    if (Get-Command tailscale -ErrorAction SilentlyContinue) { return $true }
    return [bool]($env:ProgramFiles -and (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe"))
}

# What an update has done so far, so that Undo-Update can take it back.
$undo = @{ Head = $null; Branch = $null; Stashed = $false; Aside = $null; Python = $null; State = $false }

function Undo-Update {
    if (-not $undo.Head) { return }
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        Say "Putting the version from before back"
        $new = Quiet "git" @("-C", $Dir, "rev-parse", "HEAD")
        if ($undo.Branch -eq $Branch) { git -C $Dir reset --quiet --keep $undo.Head | Out-Host }
        elseif ($undo.Branch) { git -C $Dir checkout --quiet $undo.Branch | Out-Host }
        else { git -C $Dir checkout --quiet --detach $undo.Head | Out-Host }
        if ((Quiet "git" @("-C", $Dir, "rev-parse", "HEAD")) -ne $undo.Head) {
            Note "That did not work (see git's message above). The version from before is commit $($undo.Head)."
            return
        }
        if ($undo.Aside -and (Test-Path $undo.Aside)) {
            Get-ChildItem $undo.Aside -Recurse -File -Force | ForEach-Object {
                $to = Join-Path $Dir $_.FullName.Substring($undo.Aside.Length + 1)
                New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
                Move-Item -LiteralPath $_.FullName -Destination $to -Force
            }
            Remove-Item $undo.Aside -Recurse -Force
        }
        if ($undo.Stashed) {
            git -C $Dir stash pop --quiet | Out-Host
            if ($LASTEXITCODE -ne 0) { Note "Your own changes are still kept: git -C `"$Dir`" stash pop" }
        }
        if ($undo.Python -and $new -ne $undo.Head -and
            @(git -C $Dir diff --name-only $undo.Head $new -- requirements.txt).Count) {
            Note "Putting its packages back too (a minute or two)"
            & $undo.Python -m pip install --quiet --disable-pip-version-check -r (Join-Path $Dir "requirements.txt") | Out-Host
        }
        if ($undo.State) { Remove-Item (Join-Path $Dir "config/update_state.json") -Force -ErrorAction SilentlyContinue }
        Note "JARVIS is back on Mark number $(Get-Mark), as it was before."
    } finally { $ErrorActionPreference = $old }
}

# == 1. What is here, and the questions =======================================
$update = Test-Path (Join-Path $Dir ".git")
if (-not $update -and (Test-Path $Dir) -and @(Get-ChildItem $Dir -Force).Count) {
    Fail "$Dir already exists and is not a JARVIS download. Rename that folder, then run this again."
}
$wasMark = Get-Mark
if ($update) { Say "JARVIS is already in $Dir. Updating it" } else { Say "Installing JARVIS in $Dir" }

$told = $false
while (@(Get-RunningJarvis).Count) {
    if ($Yes) { Fail "Jarvis is running. Right-click its tray icon, choose Quit, then run this again." }
    if (-not $told) { Note "Jarvis is running. Right-click its icon next to the clock and choose Quit. This carries on by itself."; $told = $true }
    Start-Sleep -Seconds 2
}

$config = Join-Path $Dir "config/api_keys.json"
$isLaptop = $false
$isHub = $false
if (Get-Command Get-CimInstance -ErrorAction SilentlyContinue) {
    $isLaptop = @(Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue).Count -gt 0
}
if (-not $CodeOnly) {
    if (-not $WithTailscale -and -not (Find-Tailscale)) {
        $WithTailscale = Ask "Install Tailscale, so your phone can use JARVIS away from home?" $false
    }
    if (Get-Command Get-ScheduledTask -ErrorAction SilentlyContinue) {
        $isHub = [bool](Get-ScheduledTask -TaskName "JARVIS hub watchdog" -ErrorAction SilentlyContinue)   # made by hub-setup.ps1
    }
    if (-not $Hub -and -not $isHub -and -not $isLaptop) {
        $Hub = Ask "Will this PC stay on all day, as the hub your phone and laptop talk to?" $false
    }
    # hub-setup.ps1 connects the shared memory itself.
    if (-not $Join -and -not $Hub -and -not (Test-Path $config)) {
        $Join = Ask "Do you already use JARVIS on another PC, and want your memory and keys from it?" $false
    }
}

# == 2. Git and the code ======================================================
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Install-WithWinget "Git.Git" "Git" "https://git-scm.com/download/win"
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Fail "Git was installed, but this window can't see it yet. Close PowerShell, open it again and run this again."
    }
}
$before = $null
try {
if ($update) {
    $origin = Quiet "git" @("-C", $Dir, "remote", "get-url", "origin")
    $same = { param($u) ("$u" -replace '\.git/?$', '' -replace '/+$', '').ToLower() }
    if ((& $same $origin) -ne (& $same $Repo)) {
        Fail "The copy in $Dir comes from $origin, not from $Repo. To switch it over, run:`n     git -C `"$Dir`" remote set-url origin $Repo`n   and then this again."
    }
    git -C $Dir fetch --quiet origin "+refs/heads/${Branch}:refs/remotes/origin/${Branch}" | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "Could not reach GitHub. Check the internet connection and run this again." }
    $before = Quiet "git" @("-C", $Dir, "rev-parse", "HEAD")
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $undo.Branch = Quiet "git" @("-C", $Dir, "branch", "--show-current")
    $undo.Head = $before

    # A spare copy of settings and memory, in config\ where git never looks. The newest one is enough.
    if ($before -ne (Quiet "git" @("-C", $Dir, "rev-parse", "origin/$Branch"))) {
        $spare = Join-Path $Dir "config/before-update"
        New-Item -ItemType Directory -Force $spare | Out-Null
        foreach ($f in @("config/*.json", "memory/*.json")) {
            Copy-Item (Join-Path $Dir $f) $spare -Force -ErrorAction SilentlyContinue
        }
    }

    # Changes to Jarvis's own code files. Settings, keys and memory are not among them.
    $changed = @(git -C $Dir status --porcelain --untracked-files=no)
    if ($changed.Count) {
        Note "These code files were changed on this PC:"
        $changed | Select-Object -First 8 | ForEach-Object { Note "   $_" }
        if (-not (Ask "Set the changes aside and update? (they are kept, not deleted)" $true)) {
            Fail "Stopped before changing anything."
        }
        git -C $Dir -c user.name=Jarvis -c user.email=jarvis@localhost stash push --quiet -m "before the update of $stamp" | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "Could not set the changes aside (see git's message above)." }
        $undo.Stashed = $true
        Note "Kept. To see them again: git -C `"$Dir`" stash show -p"
    }
    # Files of yours that the new version brings a file of its own for. Git would refuse to update
    # over them, or silently replace the ones it was told to ignore.
    $aside = Join-Path $Dir "config/set-aside-$stamp"
    foreach ($f in @(git -C $Dir -c core.quotepath=off diff --name-only --no-renames --diff-filter=A HEAD "origin/$Branch")) {
        $from = Join-Path $Dir $f
        if (-not (Test-Path -LiteralPath $from -PathType Leaf)) { continue }
        $to = Join-Path $aside $f
        New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
        $undo.Aside = (Get-Item $aside).FullName
        Move-Item -LiteralPath $from -Destination $to
        Note "The new version has its own $f. Yours is kept in $aside"
    }
    if ($undo.Branch -ne $Branch) {
        git -C $Dir checkout --quiet $Branch | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "Could not switch the Jarvis folder to $Branch (see git's message above)." }
    }
    $own = Quiet "git" @("-C", $Dir, "rev-list", "--count", "origin/$Branch..HEAD")
    if ($own -and $own -ne "0") {
        if (-not (Ask "This copy has $own commit(s) that aren't on GitHub. Keep them on a branch of their own and update?" $true)) {
            Fail "Stopped before updating."
        }
        git -C $Dir branch "before-update-$stamp" | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "Could not keep those commits (see git's message above)." }
        git -C $Dir reset --quiet --keep "origin/$Branch" | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "Could not update (see git's message above). Your commits are on the branch before-update-$stamp." }
        Note "Kept on the branch before-update-$stamp"
    } else {
        git -C $Dir merge --quiet --ff-only "origin/$Branch" | Out-Host
        if ($LASTEXITCODE -ne 0) {
            Fail "Git could not update the files; its message is above. If it lists files that would be overwritten, move them out of $Dir and run this again."
        }
    }
} else {
    git clone --quiet --branch $Branch $Repo $Dir | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "The download failed. Check the internet connection and run this again." }
}
$mark = Get-Mark
Note $(if (-not $update) { "Downloaded Mark number $mark" } elseif ($wasMark -eq $mark) { "Already the newest: Mark number $mark" } else { "Updated from Mark number $wasMark to $mark" })
if ($CodeOnly) { return }

# == 3. Python and packages ===================================================
$python = $null
if ($update) { $python = Find-JarvisPython }
if (-not $python) {
    $base = Find-Python312
    if (-not $base) {
        Install-WithWinget "Python.Python.3.12" "Python 3.12" "https://www.python.org/downloads/release/python-3120/"
        $base = Find-Python312
        if (-not $base) { Fail "Python 3.12 was installed, but this window can't see it yet. Close PowerShell, open it again and run this again." }
    }
    Say "Creating a private Python environment"
    & $base -m venv --clear (Join-Path $Dir ".venv") | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "Could not create the Python environment in $Dir\.venv." }
    $python = Join-Path $Dir ".venv\Scripts\python.exe"
}
$undo.Python = $python
Say "Installing packages with $python (a few minutes the first time)"
Push-Location $Dir
try {
    $now = Quiet "git" @("rev-parse", "HEAD")
    if ($before -and $before -ne $now) {
        # The same safety net as an update from inside Jarvis: if the new version won't start,
        # the old one is put back.
        & $python -c "import sys; from core import update_guard; update_guard.begin(sys.argv[1])" $before | Out-Host
        $undo.State = $true
    }
    & $python setup.py | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "The packages are not all installed; the reason is just above." }
    if ($undo.State) {
        Say "Trying the new version"
        & $python -m core.start_check | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "The new version doesn't start on this PC; the reason is just above. Please report it." }
    }
    $undo.Head = $null          # it works: from here on nothing takes the update back

    # == 4. Shortcut ==========================================================
    $pythonw = Join-Path (Split-Path $python) "pythonw.exe"
    if (-not (Test-Path $pythonw)) { $pythonw = $python }
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "J.A.R.V.I.S.lnk"))   # the name the app itself uses
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = "`"$Dir\main.py`""
    $lnk.WorkingDirectory = $Dir
    if (Test-Path "$Dir\config\jarvis.ico") { $lnk.IconLocation = "$Dir\config\jarvis.ico" }
    $lnk.Save()

    # == 5. Tailscale, sync, hub ==============================================
    if ($WithTailscale) {
        if (-not (Find-Tailscale)) { Install-WithWinget "Tailscale.Tailscale" "Tailscale" "https://tailscale.com/download" }
        $gui = "$env:ProgramFiles\Tailscale\tailscale-ipn.exe"
        if (Test-Path $gui) { Start-Process $gui }
        Say "Tailscale: sign in with the same account as on your phone (its icon is next to the clock)"
        if (-not $Yes) { Read-Host "   Press Enter when you have signed in, or to do it later" | Out-Null }
    }
    $connected = "$(& $python jarvis_sync.py status)" -notmatch "sync is off"
    if ($connected) {
        Say "Syncing memory and settings"
        & $python jarvis_sync.py now | Out-Host
        if ($LASTEXITCODE -ne 0) { Note "Not synced yet. Jarvis tries again by itself every minute." }
    } elseif ($Join) {
        Say "Bringing memory, settings and keys over (use the SAME passphrase as on the other PC)"
        & $python jarvis_sync.py connect $Repo --allow-public | Out-Host
        if ($LASTEXITCODE -ne 0) { Note "Not connected. You can do it on Jarvis's first screen instead." }
    }
} finally {
    Pop-Location
}
} catch {
    Undo-Update
    throw
}
if ($Hub) {
    powershell -NoProfile -ExecutionPolicy Bypass -File "$Dir\hub-setup.ps1"
    return
}

# == Done =====================================================================
Write-Host "`n==============================================================" -ForegroundColor Green
Write-Host " JARVIS is ready: Mark number $mark, in $Dir" -ForegroundColor Green
Write-Host "==============================================================" -ForegroundColor Green
Write-Host " Start it with the J.A.R.V.I.S. shortcut on your desktop."
if (-not (Test-Path $config)) {
    Write-Host " Its first screen asks for a free Gemini key, or brings everything over from another PC."
}
Write-Host " In Jarvis: F1 shows everything you can say, Ctrl+K every command."
Write-Host " Later updates: say `"update yourself`", or run this same command again."
if (-not $isLaptop -and -not $isHub) {
    Write-Host " Should this PC stay on as the hub? With Jarvis closed, run:"
    Write-Host "     powershell -ExecutionPolicy Bypass -File `"$Dir\hub-setup.ps1`""
}
}
