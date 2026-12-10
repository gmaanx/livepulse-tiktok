# LivePulse Windows One-Step Setup Script
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "=== LivePulse Setup ===" -ForegroundColor Cyan

# Find Python 3.11+
$PyCmd = $null
foreach ($candidate in @("py -3.12", "py -3.13", "py -3.11", "python")) {
    try {
        $ver = Invoke-Expression "$candidate --version 2>&1"
        if ($ver -match "Python 3\.(1[1-9]|[2-9][0-9])") {
            $PyCmd = $candidate
            Write-Host "Using $ver ($candidate)" -ForegroundColor Green
            break
        }
    } catch {}
}

if (-not $PyCmd) {
    Write-Error "Python 3.11+ is required. Install Python 3.12 from https://www.python.org/downloads/ and re-run."
    exit 1
}

if (-not (Test-Path ".venv")) {
    Write-Host "Creating virtual environment (.venv)..."
    Invoke-Expression "$PyCmd -m venv .venv"
}

Write-Host "Installing Python dependencies..."
& "$Root\.venv\Scripts\python.exe" -m pip install --upgrade pip
& "$Root\.venv\Scripts\pip.exe" install -r "$Root\requirements.txt"

if (-not (Test-Path "$Root\.env")) {
    Copy-Item "$Root\.env.example" "$Root\.env"
    Write-Host "Created .env from .env.example"
}

if (Get-Command npm -ErrorAction SilentlyContinue) {
    Write-Host "Installing and building frontend dashboard..."
    Push-Location "$Root\frontend"
    npm install
    npm run build
    Pop-Location
} else {
    Write-Warning "Node.js/npm not found. Backend will still run independently without the dashboard."
}

Write-Host "Setup complete! Run .\scripts\start-all.ps1 or double-click scripts\start-all.bat" -ForegroundColor Green
