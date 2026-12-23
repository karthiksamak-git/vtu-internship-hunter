# Start VTU Internship Hunter in background on Windows
$ErrorActionPreference = "Stop"
$proc = Start-Process -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "-m app.main" -PassThru -WindowStyle Minimized
$proc.Id | Out-File -FilePath "data\hunter.pid" -Encoding ascii
Write-Host "[STARTED] VTU Internship Hunter running with PID $($proc.Id)."
