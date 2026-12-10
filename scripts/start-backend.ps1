# Start LivePulse Backend Independently (works headless or serves built frontend at http://127.0.0.1:8000)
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

$env:LIVEPULSE_HOST = $HostAddr
$env:LIVEPULSE_PORT = "$Port"
Write-Host "Starting LivePulse Backend on http://${HostAddr}:${Port} ..." -ForegroundColor Cyan
& $Py -m backend.main
