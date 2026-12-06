# Stops the background Nova and starts it again. Run this after updating Nova's code.
#   powershell -ExecutionPolicy Bypass -File scripts\restart-nova.ps1
# Add -StopOnly to just stop it.
param([switch]$StopOnly)
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$py   = Join-Path $root ".venv\Scripts\pythonw.exe"
$run  = Join-Path $root "run_nova.py"

Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like "*run_nova.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Write-Host "Background Nova stopped."

if (-not $StopOnly) {
    Start-Sleep -Seconds 1
    Start-Process -FilePath $py -ArgumentList "`"$run`"" -WorkingDirectory $root -WindowStyle Hidden
    Write-Host "Nova restarted. Open http://127.0.0.1:8000"
}
