# Start LivePulse Backend Independently (checks for port conflict before launch)
param(
    [string]$HostAddr = "127.0.0.1",
    [int]$Port = 8000
)
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = "$Root\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Error "Virtual environment not found. Run .\scripts\setup.ps1 first."
    exit 1
}

# Pre-flight port availability check so non-technical operators never see a raw Errno 10048 traceback
$busy = Get-NetTCPConnection -LocalAddress $HostAddr -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    Write-Warning "Port $Port on $HostAddr is already in use by PID $($busy[0].OwningProcess)."
    Write-Host "Re-run with another port, for example:" -ForegroundColor Yellow
    Write-Host "  .\scripts\start-backend.ps1 -Port 8088" -ForegroundColor Cyan
    exit 1
}

$env:LIVEPULSE_HOST = $HostAddr
$env:LIVEPULSE_PORT = "$Port"
Write-Host "Starting LivePulse Backend on http://${HostAddr}:${Port} ..." -ForegroundColor Cyan
& $Py -m backend.main
