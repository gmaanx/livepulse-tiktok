# Start Standalone Virtual Microcontroller Simulator (HTTP + WebSocket on 127.0.0.1:9001)
param(
    [string]$HostAddr = "127.0.0.1",
    [int]$Port = 9001,
    [switch]$EnableMqtt
)
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = "$Root\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Error "Virtual environment not found. Run .\scripts\setup.ps1 first."
    exit 1
}

$ArgsList = @("-m", "simulator.virtual_mcu", "--host", $HostAddr, "--port", $Port)
if ($EnableMqtt) {
    $ArgsList += "--mqtt"
}
Write-Host "Starting LivePulse Virtual Microcontroller on http://${HostAddr}:${Port} ..." -ForegroundColor Yellow
& $Py @ArgsList
