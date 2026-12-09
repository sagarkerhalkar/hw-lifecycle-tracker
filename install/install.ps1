# Install HW Lifecycle Tracker on Windows 10 / 11 / Server.
#   Online:   powershell -ExecutionPolicy Bypass -File install\install.ps1
#   Offline:  copy the offline bundle's wheels\ folder next to this repo, then add -Offline
#   Startup:  add -Startup to start the app automatically when Windows starts (Task Scheduler)
#   Domain:   add -Domain hwtrack.example.com when it will be reached through Cloudflare Tunnel / a reverse proxy
param([switch]$Offline, [switch]$Startup, [string]$Domain = "")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$Root = (Get-Location).Path
if ((Test-Path "$Root\wheels") -and -not $Offline) { Write-Host "Found wheels\ - installing offline"; $Offline = $true }

$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { $Python = "py"; $PyArgs = @("-3") } else {
  $py = Get-Command python -ErrorAction SilentlyContinue
  if (-not $py) { Write-Host "Install Python 3.10+ from https://www.python.org/downloads/ (tick 'Add to PATH'), or use the .exe release."; exit 1 }
  $Python = "python"; $PyArgs = @()
}
& $Python @PyArgs -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)"
if ($LASTEXITCODE -ne 0) { Write-Host "Python 3.10 or newer is required"; exit 1 }

Write-Host "Creating virtual environment in .venv"
& $Python @PyArgs -m venv .venv
$Pip = "$Root\.venv\Scripts\pip.exe"
if ($Offline) {
  & $Pip install --no-index --find-links "$Root\wheels" -r requirements.txt
  & $Pip install --no-index --find-links "$Root\wheels" -r requirements-optional.txt
} else {
  & $Pip install -r requirements.txt
  & $Pip install -r requirements-optional.txt
}

if (-not (Test-Path ".env")) {
  $content = Get-Content ".env.example"
  $secret = & "$Root\.venv\Scripts\python.exe" -c "import secrets; print(secrets.token_hex(32))"
  $apikey = & "$Root\.venv\Scripts\python.exe" -c "import secrets; print(secrets.token_urlsafe(24))"
  $pass = & "$Root\.venv\Scripts\python.exe" -c "import secrets; print(secrets.token_urlsafe(9))"
  $demo = & "$Root\.venv\Scripts\python.exe" -c "import secrets; print(secrets.token_urlsafe(8))"
  $content = $content -replace '^SECRET_KEY=.*', "SECRET_KEY=$secret" -replace '^API_KEY=.*', "API_KEY=$apikey" -replace '^ADMIN_PASSWORD=.*', "ADMIN_PASSWORD=$pass"
  if ($Domain) { $content = $content -replace '^BASE_URL=.*', "BASE_URL=https://$Domain" }
  else { $content = $content -replace '^BASE_URL=.*', "BASE_URL=http://localhost:5000" }
  $content += "", "# Password for the demo staff logins ravi and meena (only used by --seed)", "DEMO_PASSWORD=$demo"
  Set-Content -Path ".env" -Value $content -Encoding UTF8
  $info = @("HW Lifecycle Tracker - your logins (keep this file private)", "Address: $(if ($Domain) {"https://$Domain"} else {'http://localhost:5000'})",
            "Owner login: admin / $pass", "Demo staff (after start.bat --seed): amit / $demo  and  meena / $demo")
  Set-Content -Path "MY-LOGINS.txt" -Value $info -Encoding UTF8
  Write-Host ""
  Write-Host "Created .env. Your logins are saved in $Root\MY-LOGINS.txt" -ForegroundColor Green
  $info | ForEach-Object { Write-Host "  $_" }
} elseif ($Domain) {
  (Get-Content ".env") -replace '^BASE_URL=.*', "BASE_URL=https://$Domain" | Set-Content ".env" -Encoding UTF8
  Write-Host "Updated BASE_URL in .env to https://$Domain"
}

Set-Content -Path "start.bat" -Value "@echo off`r`ncd /d `"$Root`"`r`n`".venv\Scripts\python.exe`" run.py %*" -Encoding ASCII
Write-Host "Allowing port 5000 through Windows Firewall so phones on your network can connect"
try { New-NetFirewallRule -DisplayName "HW Lifecycle Tracker" -Direction Inbound -Protocol TCP -LocalPort 5000 -Action Allow -ErrorAction Stop | Out-Null } catch { Write-Host "(run as Administrator to add the firewall rule)" }

if ($Startup) {
  # Runs as SYSTEM: starts at boot even before anyone logs in, never stopped after 72 hours (Windows' default limit),
  # and restarted within a minute if it ever stops.
  $action = New-ScheduledTaskAction -Execute "$Root\start.bat" -WorkingDirectory "$Root"
  $trigger = New-ScheduledTaskTrigger -AtStartup
  $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
  Register-ScheduledTask -TaskName "HW Lifecycle Tracker" -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Force | Out-Null
  Start-ScheduledTask -TaskName "HW Lifecycle Tracker"
  Write-Host "Will start automatically with Windows (task 'HW Lifecycle Tracker'). Stop it with:"
  Write-Host "  Stop-ScheduledTask -TaskName 'HW Lifecycle Tracker'"
}
Write-Host ""
Write-Host "Done. Start with:  start.bat        (first time with demo data: start.bat --seed)"
