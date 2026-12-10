# LivePulse Quick-Start Guide

Get a complete local demonstration running in under two minutes using the standalone **Virtual Microcontroller Simulator** (no physical hardware or live TikTok stream required).

## Option A: One-Click Windows Launch

Double-click:
```text
scripts\start-all.bat
```
Or run in PowerShell:
```powershell
.\scripts\start-all.ps1
```

This starts:
1. **Virtual Microcontroller** on `http://127.0.0.1:9001` (HTTP + WebSocket, 8 independent virtual servos).
2. **LivePulse Backend + Dashboard** on `http://127.0.0.1:8000`.
3. Opens `http://127.0.0.1:8000` in your default browser.

## Option B: Manual Terminal Launch (2 Terminals)

**Terminal 1 — Start Standalone Virtual Microcontroller:**
```powershell
.\.venv\Scripts\python.exe -m simulator.virtual_mcu --host 127.0.0.1 --port 9001
```

**Terminal 2 — Start LivePulse Backend (serves API + built dashboard):**
```powershell
.\.venv\Scripts\python.exe -m backend.main
```

*(Optional)* **Terminal 3 — Frontend Hot-Reload Dev Server (developers only):**
```powershell
cd frontend
npm run dev
```
Open `http://127.0.0.1:5173` (proxies `/api` and `/ws` to port `8000`).

## Option C: Headless Backend Only (No Dashboard)

The backend is completely self-contained and runs without Node.js or `frontend/dist`:
```powershell
.\scripts\start-backend.ps1
```
Inspect live health and Swagger API docs at `http://127.0.0.1:8000/docs`.

## 5-Minute Walkthrough in the Dashboard

1. **Overview**: Confirm the top bar shows `SIMULATION MODE` and `SIMULATED MCU · HTTP`. Review the conservative hardware safety limits and live latency telemetry.
2. **8-Servo Control**: Slide any servo channel (`CH 1` – `CH 8`) within its safe angle band (`15°–165°`) and click **Move**. Observe the gauge needle update and notice the `SIMULATED ACK` badge distinguishing virtual responses from physical sensor feedback.
3. **Simulation Lab**:
   - Click **Run Gift Streak (5x)** with duplicate and out-of-order injection checked. Verify only the true confirmed quantity triggers the matched servo rule.
   - Click **Simultaneous All-Channel Burst** to trigger all 8 independent servo queues concurrently.
   - Click **Disconnect MCU** to simulate a local network failure, observe heartbeat loss, then click **Recover Virtual MCU**.
4. **Event Mapping**: Click **Dry-Run Test** on any rule to verify matching without actuating servos, or edit a rule and save to hot-reload immediately without restarting.
5. **Emergency Stop**: Click the red **EMERGENCY STOP** button in the top bar at any time to block all commands and clear pending queues. Click **Manual Reset & Home** to recover and move channels to their safe angles.
