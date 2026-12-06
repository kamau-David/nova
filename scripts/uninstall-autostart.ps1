# Removes Nova's auto-start shortcut and the desktop link.
#   powershell -ExecutionPolicy Bypass -File scripts\uninstall-autostart.ps1
# Add -Stop to also stop the Nova that is running in the background right now.
param([switch]$Stop)
$ErrorActionPreference = "Stop"

Remove-Item (Join-Path ([Environment]::GetFolderPath("Startup")) "Nova.lnk") -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath("Desktop")) "Nova.url") -ErrorAction SilentlyContinue
Write-Host "Auto-start and desktop link removed."

if ($Stop) {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like "*run_nova.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Write-Host "Background Nova stopped."
}
