# One-command local demo launcher for Windows PowerShell
$ErrorActionPreference = "Stop"

if (-not (Test-Path "venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment..."
    python -m venv venv
    & ".\venv\Scripts\python.exe" -m pip install --upgrade pip
    & ".\venv\Scripts\python.exe" -m pip install -r requirements.txt
}

$env:APP_ENV = "development"
$env:SEED_DEMO = "1"
$env:SKIP_NETWORK_CHECK = "true"

Write-Host "Initializing demo database (if empty)..."
& ".\venv\Scripts\python.exe" -m scripts.init_db

Write-Host "Starting QR Attendance at http://127.0.0.1:8000 ..."
& ".\venv\Scripts\python.exe" -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
