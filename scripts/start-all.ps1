# Launch Virtual Microcontroller Simulator + LivePulse Backend (+ Built Dashboard) on Windows
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = "$Root\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Host "First-time launch detected; running setup..." -ForegroundColor Yellow
    & "$PSScriptRoot\setup.ps1"
}

Write-Host "Starting Virtual Microcontroller (127.0.0.1:9001) in background window..." -ForegroundColor Yellow
$SimProc = Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$PSScriptRoot\start-simulator.ps1`"" -PassThru

Start-Sleep -Seconds 2

Write-Host "Starting LivePulse Backend + Dashboard (http://127.0.0.1:8000)..." -ForegroundColor Cyan
$BackProc = Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$PSScriptRoot\start-backend.ps1`"" -PassThru

Start-Sleep -Seconds 2
Write-Host ""
Write-Host "LivePulse is running:" -ForegroundColor Green
Write-Host "  Dashboard & API: http://127.0.0.1:8000"
Write-Host "  Virtual MCU:     http://127.0.0.1:9001/api/v1/status"
Write-Host "  API Docs:        http://127.0.0.1:8000/docs"
Write-Host ""
Start-Process "http://127.0.0.1:8000"
