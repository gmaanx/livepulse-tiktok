# LivePulse — Real-Time TikTok LIVE to 8-Servo IoT Automation

LivePulse is a production-oriented, modular Python + React application that translates real-time TikTok LIVE viewer interactions (gifts, cumulative gift streaks, likes, comments, follows, and shares) into safe, independent commands sent over a local network (`HTTP`, `WebSocket`, or `MQTT`) to a microcontroller controlling **eight independent servos**.

> **Honest Scope & Status Notice**
> - **Completed & Verified:** Full async Python backend, cumulative gift streak processor, indexed rule engine, hardware safety controller, 8 independent servo channel controllers, HTTP/WebSocket/MQTT local network adapters, standalone Virtual Microcontroller simulator, React/TypeScript operational dashboard, 33 automated tests, and 100/1,000/10,000-event local benchmarks.
> - **Pending Client Validation:** Live connection testing against an authorized active TikTok LIVE stream and physical hardware acceptance testing against the client's microcontroller/servo rig remain explicitly marked as **pending** until hardware and an authorized stream are provided.
> - **Unofficial API Disclosure:** TikTok LIVE ingestion uses the open-source **`TikTokLive` v7.0.1** library (Modified AGPL-3.0) with EulerStream signing. See [docs/tiktok-live-guide.md](docs/tiktok-live-guide.md) and [docs/third-party-licenses.md](docs/third-party-licenses.md).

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
- **33 / 33 tests passing** in 18.13s across normalizer, gift streaks, rule engine, safety controller, 8-servo controller, real TCP HTTP/WebSocket/MQTT transports, virtual MCU, TikTok connector error handling, E2E pipeline, and 100 / 1,000 / 10,000 event load tests.

### Local Simulated Benchmarks (`.\.venv\Scripts\python.exe benchmarks\run_benchmarks.py`)
*(Local loopback workloads only—not live TikTok internet or physical mechanical servo latency.)*

| Workload | Events | Throughput (events/s) | Norm p50 | Rule p50 | Software E2E p50 | Software E2E p95 | Software E2E p99 | Peak Queue | RSS Delta |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Localhost WebSocket → Virtual MCU | 100 | 1,231.5 | 0.034 ms | 0.010 ms | **2.023 ms** | 11.810 ms | 13.445 ms | 3 | +0.36 MB |
| Localhost HTTP → Virtual MCU | 100 | 311.3 | 0.043 ms | 0.013 ms | **17.780 ms** | 33.900 ms | 41.396 ms | 5 | +1.26 MB |
| Pipeline Saturation Load | 10,000 | **11,187.5** | 0.018 ms | 0.007 ms | **1.310 ms** | 2.878 ms | 65.909 ms | 21 | +5.84 MB |

---

## Repository Structure

```text
livepulse-tiktok/
├── backend/         # FastAPI app, models, pipeline, safety, 8-servo manager, transports, connectors, SQLite
├── frontend/        # React + TypeScript + Vite compact engineering dashboard
├── simulator/       # Standalone Virtual Microcontroller (HTTP/WS/MQTT) + local MQTT 3.1.1 broker
├── tests/           # 33 unit, integration, E2E, and 100/1k/10k load tests
├── benchmarks/      # Reproducible benchmark script and measured JSON results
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

- [Installation Guide](docs/installation-guide.md)
- [Quick-Start Guide](docs/quick-start-guide.md)
- [Configuration Reference](docs/configuration-reference.md)
- [TikTok LIVE Connection Guide & Feasibility Assessment](docs/tiktok-live-guide.md)
- [Microcontroller Integration Guide](docs/microcontroller-integration-guide.md)
- [Network Protocol Specification (HTTP / WS / MQTT)](docs/network-protocol-spec.md)
- [Hardware Safety & Limitations](docs/safety-limitations.md)
- [Troubleshooting Guide](docs/troubleshooting-guide.md)
- [Testing Instructions](docs/testing-instructions.md)
- [Benchmark Report](docs/benchmark-report.md)
- [Requirement Traceability Matrix](docs/requirement-traceability.md)
- [Client Handover Checklist](docs/client-handover-checklist.md)
- [Third-Party Licenses & Unofficial API Disclosure](docs/third-party-licenses.md)
