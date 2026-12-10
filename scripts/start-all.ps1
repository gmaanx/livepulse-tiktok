# Launch Virtual Microcontroller Simulator + LivePulse Backend (+ Built Dashboard) on Windows
param(
    [int]$BackendPort = 8000,
    [int]$SimulatorPort = 9001
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = "$Root\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Host "First-time launch detected; running setup..." -ForegroundColor Yellow
    & "$PSScriptRoot\setup.ps1"
}

# Automatically pick an alternate port if default 8000 is already occupied on this PC
while (Get-NetTCPConnection -LocalAddress "127.0.0.1" -LocalPort $BackendPort -State Listen -ErrorAction SilentlyContinue) {
    Write-Warning "Port $BackendPort is already in use; switching LivePulse backend to port $($BackendPort + 1)..."
    $BackendPort += 1
}

if (-not (Get-NetTCPConnection -LocalAddress "127.0.0.1" -LocalPort $SimulatorPort -State Listen -ErrorAction SilentlyContinue)) {
    Write-Host "Starting Virtual Microcontroller (127.0.0.1:$SimulatorPort) in background window..." -ForegroundColor Yellow
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$PSScriptRoot\start-simulator.ps1`"", "-Port", "$SimulatorPort" | Out-Null
    Start-Sleep -Seconds 2
} else {
    Write-Host "Virtual Microcontroller already listening on 127.0.0.1:$SimulatorPort." -ForegroundColor Yellow
}

Write-Host "Starting LivePulse Backend + Dashboard (http://127.0.0.1:$BackendPort)..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$PSScriptRoot\start-backend.ps1`"", "-Port", "$BackendPort" | Out-Null

Start-Sleep -Seconds 2
Write-Host ""
Write-Host "LivePulse is running:" -ForegroundColor Green
Write-Host "  Dashboard & API: http://127.0.0.1:$BackendPort"
Write-Host "  Virtual MCU:     http://127.0.0.1:$SimulatorPort/api/v1/status"
Write-Host "  Diagnostics API: http://127.0.0.1:$BackendPort/api/diagnostics"
Write-Host ""
Start-Process "http://127.0.0.1:$BackendPort"
