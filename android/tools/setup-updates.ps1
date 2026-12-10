<#
  One-time setup so the Jarvis phone app updates itself (no USB debugging, no cable).

  Run this on the PC whose Android Studio last installed Jarvis on your phone, in PowerShell:
      cd $env:USERPROFILE\jarvis\android\tools
      powershell -ExecutionPolicy Bypass -File .\setup-updates.ps1

  It takes that PC's Android signing key (the one Android Studio already signs your builds with), so the
  builds GitHub makes install straight over the app on your phone. If the GitHub CLI (gh) is installed and
  signed in, it stores the key as a repository secret for you; otherwise it copies it to the clipboard and
  tells you where to paste it.
#>
$ErrorActionPreference = "Stop"
$repo = "Yugam2508/Mark-LVII"
$key = Join-Path $env:USERPROFILE ".android\debug.keystore"

if (-not (Test-Path $key)) {
    Write-Host "No Android signing key at $key." -ForegroundColor Yellow
    Write-Host "Open the android folder in Android Studio and press Run once (that creates it), then run this again."
    exit 1
}

$b64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes($key))
$address = $null
$assets = Join-Path $PSScriptRoot "..\app\src\main\assets\default_address.txt"
if (Test-Path $assets) { $address = (Get-Content $assets -Raw).Trim() }

if (Get-Command gh -ErrorAction SilentlyContinue) {
    $b64 | gh secret set ANDROID_KEYSTORE_B64 --repo $repo
    if ($address) { $address | gh secret set JARVIS_PC_ADDRESS --repo $repo }
    Write-Host "Done: the signing key$(if ($address) { ' and your PC address' }) are stored as secrets on $repo." -ForegroundColor Green
} else {
    Set-Clipboard -Value $b64
    Write-Host "The signing key is on your clipboard." -ForegroundColor Green
    Write-Host "1. Open https://github.com/$repo/settings/secrets/actions/new"
    Write-Host "2. Name: ANDROID_KEYSTORE_B64   Secret: paste (Ctrl+V)   then Add secret."
    if ($address) {
        Write-Host "3. Optional, so a fresh install connects by itself: another secret named JARVIS_PC_ADDRESS with the value $address"
    }
}
Write-Host ""
Write-Host "Then open https://github.com/$repo/actions and, if GitHub asks, press 'I understand my workflows, go ahead and enable them'."
Write-Host "Every change to the app on main now builds a release that Jarvis installs from PROTOCOLS > System update."
