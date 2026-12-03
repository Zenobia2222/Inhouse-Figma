# ProtoForge One-Click Standalone Launcher (Windows PowerShell)
param(
    [int]$Port = 8000,
    [switch]$RebuildFrontend
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($RebuildFrontend -or -not (Test-Path "$Root\frontend\dist\index.html")) {
    Write-Host "[1/2] Building React frontend bundle..." -ForegroundColor Cyan
    Push-Location "$Root\frontend"
    if (-not (Test-Path "node_modules")) { npm install }
    npm run build
    Pop-Location
}

$VenvPy = "$Root\backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Host "[setup] Creating Python virtual environment..." -ForegroundColor Cyan
    python -m venv "$Root\backend\.venv"
    & "$Root\backend\.venv\Scripts\pip.exe" install -r "$Root\backend\requirements.txt"
}

Write-Host "[2/2] Starting ProtoForge AI Prototype Workbench on http://127.0.0.1:$Port ..." -ForegroundColor Green
Push-Location "$Root\backend"
& $VenvPy -m uvicorn app.main:app --host 0.0.0.0 --port $Port --workers 1
Pop-Location
