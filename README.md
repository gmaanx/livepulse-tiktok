# LivePulse — Real-Time TikTok LIVE to 8-Servo IoT Automation

LivePulse is a production-oriented, modular Python + React application that translates real-time TikTok LIVE viewer interactions (gifts, cumulative gift streaks, likes, comments, follows, and shares) into safe, independent commands sent over a local network (`HTTP`, `WebSocket`, or `MQTT`) to a microcontroller controlling **eight independent servos**.

> **Honest Scope & Status Notice**
> - **Completed & Verified:** Full async Python backend, cumulative gift streak processor, indexed rule engine, hardware safety controller (FIFO motion slots, closed-form command accounting), 8 independent servo channel controllers, HTTP/WebSocket/MQTT local network adapters, standalone Virtual Microcontroller simulator, React/TypeScript operational dashboard (diagnostics, config backup/restore, live command lifecycle reconciliation), **47 automated tests** (including 9 network chaos scenarios), reconciled 100/1,000/10,000-event local benchmarks, a 30.25-second smoke soak run, and a **Phase 10 passive read-only real TikTok LIVE validation** (`470.02 s` on `@caothulienquan.official`: `226` live events incl. `15` real gift packets & a 2-Rose cumulative streak, `72/72` reconciled Virtual MCU commands, `0` errors; see [docs/phase10-live-validation-report.md](docs/phase10-live-validation-report.md)).
> - **Pending Client Validation:** Physical hardware acceptance testing against the client's microcontroller/servo rig, full 1h/8h/12h target-host soak runs, and live verification on the client's target creator account (including any `on_complete` / `on_threshold` / multi-servo gift rules not triggered organically during Phase 10) remain explicitly marked as **pending**.
> - **Unofficial API Disclosure:** TikTok LIVE ingestion uses the open-source **`TikTokLive` v7.0.1** library (Modified AGPL-3.0) with EulerStream signing. See [docs/tiktok-live-guide.md](docs/tiktok-live-guide.md), [docs/known-limitations.md](docs/known-limitations.md), and [docs/third-party-licenses.md](docs/third-party-licenses.md).

---

## System Pipeline

```text
TikTok LIVE (Live Mode) / Simulation Lab (Sim Mode)
  → Event Normalizer
  → TTL Deduplication & Cumulative Gift Streak Processor
  → O(1) Indexed Rule Engine (Hot-Reloadable, Multi-Servo, Priority)
  → Hardware Safety Controller (Bounds, Cooldown, Rate Caps, Power Budget, E-STOP)
  → Eight Independent Bounded Servo Queues (CH 1..8)
  → Pluggable Network Transport (HTTP | WebSocket | MQTT)
  → Standalone Virtual Microcontroller / Physical Microcontroller
  → Eight Independent Servos
```

Editable architecture, workflow, and device sequence diagrams are located in [`docs/diagrams/`](docs/diagrams/):
- [`system-architecture.drawio`](docs/diagrams/system-architecture.drawio)
- [`event-processing-workflow.drawio`](docs/diagrams/event-processing-workflow.drawio)
- [`device-communication-sequence.drawio`](docs/diagrams/device-communication-sequence.drawio)

---

## Quick Start (Windows — 2 Steps)

### 1. Install Dependencies
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

### 2. Launch Virtual Microcontroller + Backend + Dashboard
Double-click `scripts\start-all.bat` or run:
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-all.ps1
```
- **Dashboard & REST API:** `http://127.0.0.1:8000`
- **OpenAPI / Swagger Docs:** `http://127.0.0.1:8000/docs`
- **Virtual Microcontroller:** `http://127.0.0.1:9001`

### Run Backend Independently (Headless, No Dashboard Required)
```powershell
.\.venv\Scripts\python.exe -m simulator.virtual_mcu --host 127.0.0.1 --port 9001
.\.venv\Scripts\python.exe -m backend.main
```

### Run with Docker Compose (Includes Eclipse Mosquitto MQTT Broker)
```bash
docker compose up --build
```

---

## Key Engineering Highlights

1. **Cumulative Gift Streak Accuracy (`backend/pipeline/streak_processor.py`)**
   - Tracks streaks independently per `(user_id, gift_id, streak_id)`.
   - Computes exact incremental deltas from TikTok cumulative `repeat_count` values—never double-counting cumulative totals as independent gifts.
   - Suppresses duplicate events and out-of-order late packets (both mid-streak and post-completion via completed streak tombstones).
   - Supports all three execution policies: `on_complete`, `on_increment`, and `on_threshold` (with per-streak latching).
   - Handles interrupted streaks via configurable expiration timeout and safe reconnect tombstoning.

2. **Independent Eight-Servo Control (`backend/servo/`)**
   - Eight isolated `asyncio.Task` channel workers (`CH 1`–`CH 8`) with bounded queues; activity or slow responses on Channel 1 never block Channels 2–8 or the event listener.
   - Configurable queue policies per channel: `fifo`, `drop_newest`, `replace_pending`, and `coalesce`.
   - Explicitly separates `REQUESTED_ONLY`, `SIMULATED_ACKNOWLEDGED`, `CONTROLLER_ACKNOWLEDGED` (open-loop), and `PHYSICALLY_VERIFIED` (sensor-backed) positions.

3. **Safety-Critical Hardware Boundary (`backend/safety/controller.py`)**
   - Conservative defaults (`15°–165°`, `max_simultaneous_moving_servos=2`, `max_power_budget_ma=1200`) until client hardware specifications are confirmed.
   - Enforces angle/duration limits, per-servo cooldowns, global/per-servo rate caps, stale TTL expiration, no stale replay on reconnect or restart, and immediate Emergency Stop + Manual Reset.
   - Never blindly retries movement commands when execution status is unknown; bounded retries activate **only** when both config and device capabilities confirm `command_id` idempotency.

4. **Pluggable Local Network Transports (`backend/transports/`)**
   - **HTTP** (`httpx` pooled keep-alive), **WebSocket** (`websockets` full-duplex correlated frames), and **MQTT** (`paho-mqtt` v2 thread-safe asyncio bridge, Windows & Linux compatible).
   - Includes a standalone **Virtual Microcontroller** (`simulator/virtual_mcu.py`) over real localhost TCP sockets with fault injection (disconnections, delayed ACKs, packet loss, errors, recovery) plus a pure-Python local MQTT 3.1.1 test broker (`simulator/mqtt_test_broker.py`).

5. **Compact Operational Dashboard (`frontend/`)**
   - Built with React, TypeScript, and Vite using semantic accessible HTML and tabular instrumentation styling.
   - Views: **Overview**, **8-Servo Control** (with SVG angle gauges and manual test controls), **Event Mapping** (CRUD, validation, dry-run test, JSON import/export), **Event Monitor** (searchable/filterable log), **Simulation Lab**, **Settings** (hot-reload), and a persistent **Emergency Stop** bar.

---

## Verified Test & Benchmark Results

### Automated Tests (`.\.venv\Scripts\pytest.exe -v`)
- **47 / 47 tests passing** in `26.76s` across normalizer, gift streaks, rule engine, safety controller, 8-servo controller, real TCP HTTP/WebSocket/MQTT transports, virtual MCU, TikTok connector error handling, E2E pipeline, 100/1k/10k load tests, **Phase 9 hardening regression tests**, and **9 network chaos scenarios**.

### Local Simulated Benchmarks (`.\.venv\Scripts\python.exe benchmarks\run_benchmarks.py`)
*(Local loopback workloads only—not live TikTok internet or physical mechanical servo latency. Every workload asserts closed-form command reconciliation `unaccounted == 0`.)*

| Workload | Events | Throughput (events/s) | Norm p50 | Rule p50 | Software E2E p50 | Software E2E p95 | Software E2E p99 | Peak Queue | Unaccounted |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Localhost WebSocket → Virtual MCU | 100 | 1,303.3 | 0.031 ms | 0.010 ms | **1.968 ms** | 18.067 ms | 19.289 ms | 6 | **0** |
| Localhost HTTP → Virtual MCU | 100 | 287.7 | 0.050 ms | 0.015 ms | **18.947 ms** | 34.570 ms | 41.542 ms | 5 | **0** |
| Pipeline Saturation Load | 10,000 | **11,020.9** | 0.018 ms | 0.006 ms | **1.379 ms** | 2.354 ms | 2.501 ms | 21 | **0** |

### Soak Harness (`.\.venv\Scripts\python.exe benchmarks\run_soak.py`)
- **30.25s Smoke Soak Verified:** `458` events, `379` created / `369` acknowledged / `0` unaccounted, `91.09 → 92.72 MB` RSS, `3.22%` avg CPU, `308 KB` SQLite DB (`0` DB errors), `2/2` injected disconnect recoveries.
- **Extended Presets Ready:** `--preset 1h`, `--preset 8h`, and `--preset 12h` (run on target operator host before multi-hour shows).

---

## Repository Structure

```text
livepulse-tiktok/
├── backend/         # FastAPI app, models, pipeline, safety, 8-servo manager, transports, connectors, SQLite
├── frontend/        # React + TypeScript + Vite compact engineering dashboard
├── simulator/       # Standalone Virtual Microcontroller (HTTP/WS/MQTT) + local MQTT 3.1.1 broker
├── tests/           # 47 unit, integration, E2E, hardening, network chaos, and 100/1k/10k load tests
├── benchmarks/      # Reproducible benchmark & soak (smoke/1h/8h/12h) runners and JSON results
├── configs/         # Clearly labeled example configuration & Mosquitto config
├── docs/            # Installation, protocol spec, safety, benchmarks, handover, traceability, draw.io diagrams
├── scripts/         # Windows PowerShell & batch setup/start scripts
├── Dockerfile.backend
├── Dockerfile.simulator
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

## Documentation Index

- **[Phase 10 Real-World TikTok LIVE Validation Report](docs/phase10-live-validation-report.md)**
- **[Production Readiness Audit (Phase 9)](docs/production-readiness-audit.md)**
- **[First-Time Operator Setup Checklist](docs/client-setup-checklist.md)**
- **[Hardware Compatibility & Reference Firmware Templates](docs/hardware-compatibility.md)**
- **[Known Limitations & Unresolved Dependencies](docs/known-limitations.md)**
- [Installation Guide](docs/installation-guide.md)
- [Quick-Start Guide](docs/quick-start-guide.md)
- [Configuration Reference](docs/configuration-reference.md)
- [TikTok LIVE Connection Guide & Feasibility Assessment](docs/tiktok-live-guide.md)
- [Microcontroller Integration Guide](docs/microcontroller-integration-guide.md)
- [Network Protocol Specification (HTTP / WS / MQTT)](docs/network-protocol-spec.md)
- [Hardware Safety & Limitations](docs/safety-limitations.md)
- [Troubleshooting Guide](docs/troubleshooting-guide.md)
- [Testing Instructions](docs/testing-instructions.md)
- [Benchmark & Soak Test Report](docs/benchmark-report.md)
- [Requirement Traceability Matrix](docs/requirement-traceability.md)
- [Client Handover Checklist](docs/client-handover-checklist.md)
- [Third-Party Licenses & Unofficial API Disclosure](docs/third-party-licenses.md)
