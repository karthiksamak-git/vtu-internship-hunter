$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment not found at $PythonExe. Run .\scripts\install_windows.ps1 first."
    exit 1
}

$LogDir = Join-Path $ProjectRoot "data\logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

Write-Host "==================================================" -ForegroundColor Cyan
Write-Host " VTU Internship Hunter v2.0 - Continuous Monitor" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "Project : $ProjectRoot"
Write-Host "Logs    : $LogDir"
Write-Host "CDP URL : http://127.0.0.1:9222 (Ensure Chrome is running)"
Write-Host "Stop    : Press Ctrl+C once for graceful shutdown"
Write-Host ""

& $PythonExe -m app.main
$ExitCode = $LASTEXITCODE

Write-Host ""
Write-Host "[STOPPED] VTU Internship Hunter exited with code $ExitCode." -ForegroundColor Yellow
exit $ExitCode
