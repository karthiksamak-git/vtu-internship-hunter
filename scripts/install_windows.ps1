# Windows Installation Script for VTU Internship Hunter
$ErrorActionPreference = "Stop"

Write-Host "[SETUP] Creating Python virtual environment..."
python -m venv .venv

Write-Host "[SETUP] Installing Python dependencies..."
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -r requirements.txt

Write-Host "[SETUP] Installing Playwright Chromium browser..."
.\.venv\Scripts\playwright.exe install chromium

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "[SETUP] Created .env from .env.example. Please edit .env with your settings."
}
if (-not (Test-Path "config\settings.yaml")) {
    Copy-Item "config\settings.example.yaml" "config\settings.yaml"
    Write-Host "[SETUP] Created config\settings.yaml from example."
}

Write-Host "[DONE] Windows setup complete. Run .\scripts\start_windows.ps1 to start."
