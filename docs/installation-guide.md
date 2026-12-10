# LivePulse Installation Guide

This guide covers installing LivePulse on Windows 10/11, Linux, or macOS, as well as optional Docker deployment.

## 1. Prerequisites

| Requirement | Minimum Version | Notes |
|---|---|---|
| **Python** | 3.11+ (tested on 3.12) | Required for backend, virtual MCU simulator, and test suite |
| **Node.js & npm** | Node 18+ (tested on 22) | Optional — only required to rebuild or run the React dashboard in dev mode; the backend runs independently without it |
| **Git** | Any modern version | For cloning the repository |
| **Docker Desktop** (optional) | Compose v2 | Optional — for running Eclipse Mosquitto + containerized services |

## 2. Windows One-Step Installation (Recommended for Non-Technical Operators)

1. Open **PowerShell** in the project folder (`livepulse-tiktok`).
2. Run the automated setup script:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

This script automatically:
- Detects Python 3.11+ (`py -3.12` / `py -3.13` / `python`).
- Creates an isolated virtual environment at `.venv\`.
- Installs all Python dependencies from `requirements.txt`.
- Copies `.env.example` to `.env` if not already present.
- Installs and compiles the React dashboard into `frontend\dist\` if Node.js is available.

## 3. Manual Installation (Windows / Linux / macOS)

### Windows (PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -r requirements.txt
Copy-Item .env.example .env

# Optional: build web dashboard
cd frontend
npm install
npm run build
cd ..
```

### Linux / macOS

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
cp .env.example .env

# Optional: build web dashboard
cd frontend && npm install && npm run build && cd ..
```

## 4. Optional Docker Installation

The repository includes `docker-compose.yml` launching:
- `virtual-mcu` (bound to `127.0.0.1:9001` only)
- `mosquitto` (Eclipse Mosquitto 2 MQTT broker bound to `127.0.0.1:1883` only)
- `backend` (LivePulse FastAPI backend bound to `127.0.0.1:8000` only)

```bash
docker compose up --build
```

> **Security Note:** All default bindings use `127.0.0.1` so the device control API is never exposed publicly on the internet by default.

## 5. Verifying Installation

Run the automated test suite to verify every module works in your environment:

```powershell
.\.venv\Scripts\pytest.exe -v
```
