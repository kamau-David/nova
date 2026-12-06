# Makes Nova start by itself, hidden, every time you log in to Windows. No admin rights needed.
# Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
# Add -NoStart if you do not want it to start right now.
param([switch]$NoStart)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$py   = Join-Path $root ".venv\Scripts\pythonw.exe"
$run  = Join-Path $root "run_nova.py"
if (-not (Test-Path $py))  { throw "Cannot find $py. Create the virtual environment first: python -m venv .venv" }
if (-not (Test-Path $run)) { throw "Cannot find $run." }

$shell = New-Object -ComObject WScript.Shell

# 1. Shortcut in the Startup folder: Windows runs it at every login.
$startupLink = Join-Path ([Environment]::GetFolderPath("Startup")) "Nova.lnk"
$s = $shell.CreateShortcut($startupLink)
$s.TargetPath       = $py
$s.Arguments        = "`"$run`""
$s.WorkingDirectory = $root
$s.WindowStyle      = 7
$s.Description      = "Nova personal assistant (background server)"
$s.Save()
Write-Host "Auto-start installed: $startupLink"

# 2. Desktop link that opens the Nova page in your browser.
$urlFile = Join-Path ([Environment]::GetFolderPath("Desktop")) "Nova.url"
Set-Content -Path $urlFile -Value "[InternetShortcut]`r`nURL=http://127.0.0.1:8000`r`n" -Encoding ASCII
Write-Host "Desktop link created: $urlFile"

if (-not $NoStart) {
    Start-Process -FilePath $py -ArgumentList "`"$run`"" -WorkingDirectory $root -WindowStyle Hidden
    Write-Host "Nova is starting in the background. Open http://127.0.0.1:8000 in a few seconds."
    Write-Host "If a terminal already has Nova running on port 8000, stop it there first."
}
