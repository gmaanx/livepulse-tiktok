# LivePulse Benchmark & Soak Test Report

> **Honest Measurement Disclaimer:** All metrics below were actually measured locally on Windows 11 against the standalone Virtual Microcontroller over `127.0.0.1` and an in-process saturation harness. These figures reflect **software pipeline and local loopback network latency only**—they must **not** be interpreted as real-world TikTok internet propagation latency or physical RC servo mechanical travel time.

## 1. Measurement Environment

- **Benchmark Timestamp (UTC):** `2026-12-10T08:02:10Z`
- **Smoke Soak Timestamp (UTC):** `2026-12-10T08:03:52Z`
- **Operating System:** Windows 11 (12 logical CPU cores)
- **Python Version:** 3.12.0
- **Raw Artifacts:**
  - [`benchmarks/results/latest_benchmark.json`](../benchmarks/results/latest_benchmark.json)
  - [`benchmarks/results/soak_smoke.json`](../benchmarks/results/soak_smoke.json)
- **Reproduce Commands:**
  ```powershell
  .\.venv\Scripts\python.exe benchmarks\run_benchmarks.py
  .\.venv\Scripts\python.exe benchmarks\run_soak.py --preset smoke
  ```

---

## 2. Measured Throughput & Latency Summary (Local Simulated Workloads)

| Workload | Transport Mode | Events | Throughput (events/s) | Norm p50 (ms) | Rule Eval p50 (ms) | Dispatch p50 (ms) | Software E2E p50 (ms) | Software E2E p95 (ms) | Software E2E p99 (ms) | Peak Total Queue | RSS Delta (MB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `ws_steady_100` | Real localhost WebSocket → Virtual MCU | 100 | 1,303.3 | 0.031 | 0.010 | 1.643 | **1.968** | **18.067** | **19.289** | 6 | +0.47 |
| `http_steady_100` | Real localhost HTTP → Virtual MCU | 100 | 287.7 | 0.050 | 0.015 | 12.607 | **18.947** | **34.570** | **41.542** | 5 | +1.46 |
| `http_burst_100` | Real localhost HTTP → Virtual MCU (unpaced) | 100 | 6,497.4 | 0.020 | 0.007 | 7.303 | 116.155 | 197.565 | 203.272 | 74 | +1.19 |
| `http_burst_1000` | Real localhost HTTP → Virtual MCU (unpaced) | 1,000 | 5,864.5 | 0.019 | 0.007 | 7.863 | 267.469 | 369.964 | 390.898 | 98 | +3.70 |
| `pipeline_load_100` | In-process pipeline saturation | 100 | 9,091.7 | 0.019 | 0.007 | 0.003 | 1.396 | 2.487 | 2.950 | 21 | +0.19 |
| `pipeline_load_1000` | In-process pipeline saturation | 1,000 | 6,014.7 | 0.018 | 0.007 | 0.003 | 1.386 | 2.394 | 74.945 | 21 | -1.48 |
| `pipeline_load_10000` | In-process pipeline saturation | 10,000 | **11,020.9** | 0.018 | 0.006 | 0.003 | **1.379** | **2.354** | **2.501** | 21 | +11.20 |

---

## 3. Closed-Form Command Lifecycle Reconciliation

Every workload asserts `created == acknowledged + rejected_safety + dropped_queue + replaced + coalesced + expired + failed + cancelled + execution_unknown + active` with **`unaccounted == 0`**:

| Workload | Created | Acknowledged | Safety Rejected | Queue Dropped | Replaced | Coalesced | Expired / Failed / Cancelled / Unknown | Unaccounted |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ws_steady_100` | 125 | 125 | 0 | 0 | 0 | 0 | 0 / 0 / 0 / 0 | **0** |
| `http_steady_100` | 125 | 123 | 0 | 0 | 0 | 2 | 0 / 0 / 0 / 0 | **0** |
| `http_burst_100` | 125 | 79 | 0 | 0 | 23 | 23 | 0 / 0 / 0 / 0 | **0** |
| `http_burst_1000` | 1,250 | 120 | 0 | 641 | 245 | 244 | 0 / 0 / 0 / 0 | **0** |
| `pipeline_load_100` | 125 | 83 | 0 | 0 | 21 | 21 | 0 / 0 / 0 / 0 | **0** |
| `pipeline_load_1000` | 1,250 | 201 | 786 | 0 | 131 | 132 | 0 / 0 / 0 / 0 | **0** |
| `pipeline_load_10000` | 12,500 | 201 | 12,036 | 0 | 131 | 132 | 0 / 0 / 0 / 0 | **0** |

*Why `created` exceeds `dispatched` in burst workloads:* Under `example_config.json`, `pipeline_load_10000` injects 12,500 commands in `0.91 s`. Bounded safety rate caps (`200 cmd/s` global, `50 cmd/s` per channel) reject `12,036`, Channel 4 (`replace_pending`) supersedes `131`, and Channel 2 (`coalesce`) merges `132` into pending tail commands. Zero commands are silently lost.

---

## 4. Soak Testing (Smoke Executed; 1h / 8h / 12h Presets Ready)

### 4.1 Executed 30-Second Smoke Soak (`benchmarks/results/soak_smoke.json`)
Workload: `12 events/s` mixed gifts, 3-packet streaks, 10% duplicate packets, likes, comments, follows, and shares over real localhost HTTP to the Virtual MCU with **2 injected 1.5-second MCU disconnects**:

- **Actual Duration:** `30.25 s` (`458` events ingested, `36` duplicates suppressed)
- **Command Reconciliation:** `379` created = `369` acknowledged + `1` safety rejected + `1` expired + `5` failed (during disconnects) + `3` cancelled (queue clear on disconnect) → **`unaccounted = 0`**
- **Memory RSS:** `91.09 MB` → `92.72 MB` (`+1.63 MB`, peak `92.72 MB`)
- **CPU Usage:** `3.22%` average sampled
- **SQLite Disk Footprint:** `308.0 KB` final (`0` DB errors; periodic WAL truncation active)
- **Connection Stability:** `2 / 2` injected disconnections cleanly detected and recovered
- **Latencies:** Normalization p50 `0.067 ms`, Rule Eval p50 `0.008 ms`, Queue Wait p50 `0.076 ms`, Dispatch p50 `16.10 ms`, E2E p50 `16.79 ms` (p99 `1162.03 ms` reflects the intentional 1.5s disconnect/retry windows)

### 4.2 Commands for Extended 1-Hour, 8-Hour, and 12-Hour Soak Runs
> **Note:** 1h, 8h, and 12h soak tests were **not** executed during this build session. Run them on the target deployment PC before unattended multi-hour broadcasts:

```powershell
# 1-hour soak (saves benchmarks/results/soak_1h.json)
.\.venv\Scripts\python.exe benchmarks\run_soak.py --preset 1h --transport websocket

# 8-hour soak (saves benchmarks/results/soak_8h.json)
.\.venv\Scripts\python.exe benchmarks\run_soak.py --preset 8h --transport websocket

# 12-hour soak (saves benchmarks/results/soak_12h.json)
.\.venv\Scripts\python.exe benchmarks\run_soak.py --preset 12h --transport websocket
```

---

## 5. Engineering Takeaways

1. **WebSocket vs. HTTP Transport:** Over local loopback, WebSocket cuts median dispatch RTT from `12.61 ms` (HTTP) down to `1.64 ms` (**~7.7× lower latency**), making WebSocket the preferred local transport when firmware supports persistent sockets.
2. **Sub-Millisecond Core Pipeline:** Event normalization (`~0.02 ms` p50) and O(1) indexed rule evaluation (`~0.007 ms` p50) keep average CPU load around `3%` under steady mixed traffic.
3. **Zero Silent Loss & Bounded Disk/Memory:** Closed-form accounting (`unaccounted == 0`), bounded queues/caches, dual-table SQLite retention, and periodic WAL truncation (`308 KB` after smoke soak vs. `4.3 MB` un-truncated) keep resource usage predictable for long broadcasts.
