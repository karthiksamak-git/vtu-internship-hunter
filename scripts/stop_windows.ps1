# Stop VTU Internship Hunter on Windows
$pidFile = "data\hunter.pid"
if (Test-Path $pidFile) {
    $hunterPid = Get-Content $pidFile
    Stop-Process -Id $hunterPid -Force -ErrorAction SilentlyContinue
    Remove-Item $pidFile -Force
    Write-Host "[STOPPED] Stopped process $hunterPid."
} else {
    Write-Host "[INFO] No running PID file found."
}
