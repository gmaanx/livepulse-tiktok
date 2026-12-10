# LivePulse Testing Instructions

LivePulse includes unit, integration, end-to-end, and reproducible load tests covering every system requirement.

## 1. Running the Full Automated Test Suite

```powershell
# Windows PowerShell
.\.venv\Scripts\pytest.exe -v

# Linux / macOS
.venv/bin/pytest -v
```

### Test Modules Included

| Test File | Scope |
|---|---|
| `tests/test_normalizer.py` | All 8 event types (`gift`, `like`, `comment`, `follow`, `share`, `connect`, `disconnect`, `live_end`), malformed payloads, TikTokLive SDK object mapping |
| `tests/test_streak_processor.py` | Cumulative repeat non-double-counting, duplicate suppression, out-of-order mid/post-streak packets, overlapping streaks, interrupted/expired streaks, reconnect safety, all 3 streak policies (`on_complete`, `on_increment`, `on_threshold`) |
| `tests/test_rule_engine.py` | Priority resolution, cooldowns, comment filtering, multi-servo choreography, hot-reload, unsafe rule/config rejection |
| `tests/test_safety_controller.py` | Angle & duration bounds, cooldowns, per-servo/global frequency caps, simultaneous servo limit, power budget, stale TTL expiration, pre-reconnect stale rejection, E-STOP & reset |
| `tests/test_servo_controller.py` | Independent 8-channel non-blocking isolation, all 4 queue policies (`fifo`, `drop_newest`, `replace_pending`, `coalesce`), queue overflow, E-STOP queue clearing, position feedback distinctions |
| `tests/test_transports.py` | Real local TCP **HTTP**, **WebSocket**, and **MQTT** (via local MQTT 3.1.1 broker) tests: command delivery, duplicate command dedup, auth, disconnect & recovery, E-STOP, and proof of ZERO blind retries when idempotency is disabled |
| `tests/test_virtual_mcu.py` | Direct Virtual MCU authentication, 8-channel state, command expiration, fault injection, history, explicit `simulated: true` / `physically_verified: false` guarantees |
| `tests/test_tiktok_connector.py` | Username validation, connector compatibility check, exponential backoff + jitter bounds, offline/not-found/blocked error handling, proof of zero silent fallback to simulation |
| `tests/test_e2e_pipeline.py` | Full FastAPI app + PipelineCoordinator + SQLite + real localhost Virtual MCU over HTTP: simultaneous 8-channel triggers, gift streak deduplication, hot-reload rule creation, E-STOP/reset, restart stale command expiration |
| `tests/test_load.py` | Reproducible load tests at **100**, **1,000**, and **10,000** simulated events verifying bounded queues (`<= max_queue_size`), bounded memory RSS, and responsiveness |

## 2. Running Reproducible Performance Benchmarks

```powershell
.\.venv\Scripts\python.exe benchmarks\run_benchmarks.py
```

Outputs full JSON results to `benchmarks/results/latest_benchmark.json`.

## 3. Building & Type-Checking the Frontend

```powershell
cd frontend
npm run build
```
