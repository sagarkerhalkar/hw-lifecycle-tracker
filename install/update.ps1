# One-word update for HW Lifecycle Tracker on Windows.
#   After the first run you just type:   hwupdate
#   First time (PowerShell as Administrator):
#     irm https://raw.githubusercontent.com/sagarkerhalkar/hw-lifecycle-tracker/main/install/update.ps1 | iex
# Keeps your data (instance\), .env, MY-LOGINS.txt, .venv and backups. Stops the app, copies the new code, restarts it.
$ErrorActionPreference = "Stop"
$Task = "HW Lifecycle Tracker"
$Zip = "https://github.com/sagarkerhalkar/hw-lifecycle-tracker/archive/refs/heads/main.zip"

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
  [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
  if ($PSCommandPath) {
    Start-Process powershell -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`""
    exit
  }
  Write-Host "PowerShell ko right-click > 'Run as Administrator' se kholiye aur phir se chalaiye." -ForegroundColor Yellow
  return
}

# Where is the app installed? 1) next to this script  2) the startup task's folder  3) this folder
$Root = $null
if ($PSScriptRoot -and (Test-Path (Join-Path (Split-Path -Parent $PSScriptRoot) "run.py"))) { $Root = Split-Path -Parent $PSScriptRoot }
if (-not $Root) {
  $t = Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
  if ($t -and $t.Actions[0].WorkingDirectory -and (Test-Path (Join-Path $t.Actions[0].WorkingDirectory "run.py"))) { $Root = $t.Actions[0].WorkingDirectory }
}
if (-not $Root -and (Test-Path ".\run.py")) { $Root = (Get-Location).Path }
if (-not $Root) { Write-Host "App ka folder nahi mila. Us folder mein jaakar (jahan run.py hai) phir se chalaiye." -ForegroundColor Red; return }
Write-Host "App folder: $Root"

Write-Host "1/4  Naya version download ho raha hai..."
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$tmp = Join-Path $env:TEMP ("hwupdate-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
Invoke-WebRequest -Uri $Zip -OutFile "$tmp\app.zip" -UseBasicParsing
Expand-Archive -Path "$tmp\app.zip" -DestinationPath $tmp -Force
$src = Get-ChildItem $tmp -Directory | Where-Object { Test-Path (Join-Path $_.FullName "run.py") } | Select-Object -First 1
if (-not $src) { Write-Host "Download mein app nahi mila." -ForegroundColor Red; return }

Write-Host "2/4  App band ho raha hai..."
$hasTask = [bool](Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)
if ($hasTask) { Stop-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" |
  Where-Object { $_.CommandLine -like "*run.py*" -and ($_.ExecutablePath -like "$Root*" -or $_.CommandLine -like "*$Root*") } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2

Write-Host "3/4  Nayi files copy ho rahi hain (aapka data safe hai)..."
robocopy $src.FullName $Root /E /NFL /NDL /NJH /NJS /NP /R:2 /W:2 `
  /XD instance .venv wheels backups .git /XF .env MY-LOGINS.txt start.bat | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Host "Copy fail hua (code $LASTEXITCODE). Koi file khuli to nahi?" -ForegroundColor Red; return }
$pip = Join-Path $Root ".venv\Scripts\pip.exe"
if (Test-Path $pip) {
  # pip prints notices on stderr; Windows PowerShell 5 would treat them as errors, so run it through cmd and ignore them
  $ErrorActionPreference = "Continue"
  cmd /c "`"$pip`" install -q --disable-pip-version-check -r `"$Root\requirements.txt`" >nul 2>&1"
  if ($LASTEXITCODE -ne 0) { Write-Host "   (packages not updated - no internet? app will still start)" -ForegroundColor Yellow }
  $ErrorActionPreference = "Stop"
}
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue

# the one-word command: hwupdate (WindowsApps is already on every user's PATH)
$cmd = "@echo off`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"$Root\install\update.ps1`"`r`n"
foreach ($dir in @("$env:WINDIR", "$env:LOCALAPPDATA\Microsoft\WindowsApps")) {
  try { Set-Content -Path (Join-Path $dir "hwupdate.cmd") -Value $cmd -Encoding ASCII -ErrorAction Stop } catch { }
}

Write-Host "4/4  App start ho raha hai..."
if ($hasTask) { Start-ScheduledTask -TaskName $Task }
else { Start-Process -FilePath (Join-Path $Root "start.bat") -WorkingDirectory $Root }
$ver = (Select-String -Path (Join-Path $Root "app\__init__.py") -Pattern '__version__\s*=\s*"([^"]+)"' -ErrorAction SilentlyContinue).Matches.Groups[1].Value
Write-Host ""
Write-Host "Ho gaya! Version $ver chal raha hai. Browser mein http://localhost:5000 kholiye." -ForegroundColor Green
Write-Host "Agli baar sirf likhiye:  hwupdate" -ForegroundColor Green
