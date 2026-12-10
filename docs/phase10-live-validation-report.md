# LivePulse — Phase 10 Real-World TikTok LIVE Validation Report

**Validation Date (UTC):** `2026-12-10`  
**Target Public Livestream:** `https://www.tiktok.com/@caothulienquan.official/live` (`caothulienquan.official`, Room ID `7717543037160737537`)  
**Mode:** Strictly Passive, Read-Only `LIVE` Mode → Isolated Backend (`127.0.0.1:8089`) → Standalone Virtual Microcontroller (`127.0.0.1:9001` via local HTTP)  
**Physical Hardware Connected:** `No` (Virtual Microcontroller only; physical hardware acceptance remains pending)  
**Anonymized Runtime Evidence:** [`benchmarks/results/phase10_live_validation.json`](../benchmarks/results/phase10_live_validation.json)

---

## 1. Scope & Compliance Confirmation

| Guardrail | Verification |
|---|---|
| Stream active check via connector | `TikTokLiveClient(unique_id="caothulienquan.official").is_live()` returned `true` before connecting. |
| Strictly passive & read-only | Zero comments, likes, follows, shares, or gifts sent; zero funds spent; zero platform access restrictions bypassed. |
| Strict live vs. simulation separation | Isolated temporary SQLite database, log directory, and config copy (`0` simulated events injected; DB audit confirms `source_mode = "live"` on `226 / 226` rows). |
| No physical hardware actuation | Commands routed solely over local HTTP loopback to standalone Virtual Microcontroller (`virtual-mcu-8ch-01`, `simulated: true`, `physically_verified: false`). |
| Viewer PII anonymization | All viewer handles hashed (`viewer_<sha256[:8]>`) and all comment text omitted from saved evidence JSON; automated scan confirmed **`0` raw viewer handles** across `79` distinct DB entries; captured dashboard screenshots contain zero viewer identities. |

---

## 2. Session Metadata & Connection Stability

- **Connector:** `TikTokLive` v7.0.1 (unofficial community library, Modified AGPL-3.0) with EulerStream signing (`EulerApiSdk` v0.1.0).
- **Connected (UTC):** `2026-12-10T08:30:53.03Z` → cleanly disconnected via `POST /api/tiktok/disconnect` at `2026-12-10T08:39:02Z`.
- **Measured Observation Window:** **`470.02 seconds` (`7 minutes 50 seconds`)** continuous live connection (`460.97 s` span from first to last logged event; `21` telemetry snapshots captured at 15-second intervals over the final `300.0 s`).
- **Connection Uptime:** `21 / 21` telemetry snapshots reported `tiktok.state = "connected"` and `device.connected = true`.
- **Disconnects / Reconnects / Errors:** `0` drops, `0` reconnect attempts, `0` TikTok connector errors, `0` device transport errors, `0` `WARNING` or `ERROR` lines in `livepulse.log` across the full session and clean disconnect.

---

## 3. Observed Real LIVE Event Breakdown

All `226` recorded events originated exclusively from live broadcast room `7717543037160737537` across `77` distinct anonymized viewers:

| Event Type | Total Observed | Matched & Executed | Streaking (Active) | Unmatched | Duplicate Suppressed | Notes |
|---|---:|---:|---:|---:|---:|---|
| `like` | **134** | **27** | 0 | 107 | 0 | `27` batches (`>= 15` likes) actuated **CH 5**; `104` below threshold (`1–14`); `3` suppressed cleanly by rule cooldown (`example-like-burst:rule_cooldown_active`). |
| `comment` | **73** | 0 | 0 | 67 | **6** | `67` evaluated cleanly against `!wave` filter (`comment_filter_mismatch`); **`6` genuine TikTok initial handshake duplicates** arrived `234 ms` after connect and were suppressed by TTL deduplication (`live|comment|<msg_id>`). |
| `gift` | **15** | **6** | **2** | 7 | 0 | **7 real gift streaks** across **3 gift types** (`Rose`, `Happy Twinkle`, `Popular Vote`), including a **real multi-packet 2-Rose cumulative streak** (details below). |
| `follow` | **2** | **2** | 0 | 0 | 0 | Both real follows actuated **CH 7** (`145°` → return `90°`). |
| `share` | **1** | **1** | 0 | 0 | 0 | Real share actuated **CH 8** (`40°` → return `90°`). |
| `connect` | **1** | 0 | 0 | 1 | 0 | Initial session connection lifecycle event. |
| `live_end` | **0** | 0 | 0 | 0 | 0 | Stream remained live at end of 7m 50s passive window (verified in automated tests). |
| **Total** | **226** | **36** | **2** | **182** | **6** | **`source_mode = "live"` for 100% of events (`0` simulated).** |

### Real Live Gift & Cumulative Streak Verification

Contrary to the expectation that a gaming broadcast might contain zero gifts, **`15` real gift packets** across **`7` streaks** and **`3` gift types** arrived organically during the 7m 50s session:

| Offset (s) | Anonymized Viewer | Gift (ID) | Cumulative Qty | Rule / Channel | Status | Latency (ms) | Outcome / Streak Verification |
|---:|---|---|---:|---|---|---:|---|
| `+14.93` | `viewer_e8e3e42b` | `Rose` (`5655`) | 1 | `[EXAMPLE] Rose -> CH 1` | `completed` | 42.667 | Increment `+1` → CH 1 moved `140°` + returned `90°` |
| `+17.22` | `viewer_e8e3e42b` | `Rose` (`5655`) | 1 | — | `unmatched` | 0.170 | Terminal `repeat_end=True` (`+0` delta) cleanly ignored (`policy_not_eligible:on_increment`) |
| `+25.50` | `viewer_1b303610` | `Happy Twinkle` (`1499230`) | 1 | — | `streaking` | 0.238 | Active streak tracked (`total=1 (+1)`) |
| `+28.81` | `viewer_1b303610` | `Happy Twinkle` (`1499230`) | 1 | — | `unmatched` | 0.161 | Streak completed; no matching enabled rule |
| `+217.27` | `viewer_d27035a2` | `Popular Vote` (`13651`) | 1 | — | `streaking` | 0.102 | Active streak tracked (`total=1 (+1)`) |
| `+220.60` | `viewer_d27035a2` | `Popular Vote` (`13651`) | 1 | — | `unmatched` | 0.171 | Streak completed; no matching enabled rule |
| **`+248.04`** | **`viewer_c4a9e479`** | **`Rose` (`5655`)** | **1** | **`[EXAMPLE] Rose -> CH 1`** | **`completed`** | **43.165** | **Multi-packet streak packet 1 (`+1`) → CH 1 actuated** |
| **`+248.93`** | **`viewer_c4a9e479`** | **`Rose` (`5655`)** | **2** | **`[EXAMPLE] Rose -> CH 1`** | **`completed`** | **43.672** | **Multi-packet streak packet 2 (`2 - 1 = +1`) → CH 1 actuated** |
| **`+252.01`** | **`viewer_c4a9e479`** | **`Rose` (`5655`)** | **2** | — | **`unmatched`** | **0.240** | **Terminal `repeat_end=True` (`2 - 2 = 0`) → NO duplicate actuation!** |
| `+261.90` | `viewer_b8ba307c` | `Rose` (`5655`) | 1 | `[EXAMPLE] Rose -> CH 1` | `completed` | 40.251 | Increment `+1` → CH 1 actuated |
| `+265.21` | `viewer_b8ba307c` | `Rose` (`5655`) | 1 | — | `unmatched` | 0.225 | Terminal `repeat_end=True` (`+0` delta) cleanly ignored |
| `+376.08` | `viewer_06d15f51` | `Rose` (`5655`) | 1 | `[EXAMPLE] Rose -> CH 1` | `completed` | 44.401 | Increment `+1` → CH 1 actuated |
| `+380.06` | `viewer_06d15f51` | `Rose` (`5655`) | 1 | — | `unmatched` | 0.158 | Terminal `repeat_end=True` (`+0` delta) cleanly ignored |
| `+382.44` | `viewer_458c56f3` | `Rose` (`5655`) | 1 | `[EXAMPLE] Rose -> CH 1` | `completed` | 40.907 | Increment `+1` → CH 1 actuated |
| `+385.71` | `viewer_458c56f3` | `Rose` (`5655`) | 1 | — | `unmatched` | 0.135 | Terminal `repeat_end=True` (`+0` delta) cleanly ignored |

**Key Finding:** TikTok's real wire protocol sends a final `repeat_end=True` packet repeating the final cumulative `repeat_count` 2–4 seconds after the last tap. Across all 5 real `Rose` streaks (including the 2-Rose cumulative streak from `viewer_c4a9e479`), LivePulse produced exactly **`6` servo activations for `6` actual Roses sent**—never double-counting cumulative totals or terminal repeat-end summary packets.

> **Honest Coverage Boundary for Gift Policies:** Real live traffic validated **`on_increment`** gift triggering, **multi-packet cumulative delta calculation**, and **active/terminal streak lifecycle tracking**. High-value or specific example gift rules (`on_threshold` 5+ Finger Heart on CH 2, `on_complete` Ice Cream Cone on CH 3, multi-servo Galaxy on CH 4, and `!wave` comment trigger on CH 6) did not naturally occur on this gaming stream; those specific rule paths remain verified via isolated synthetic/automated tests (`tests/test_streak_processor.py`, `tests/test_rule_engine.py`, `tests/test_e2e_pipeline.py`) and are marked **Not Observed Live** in the acceptance table below.

---

## 4. Independent 8-Servo Execution & Closed-Form Command Accounting

Every matched live interaction generated two sequential commands (target angle move + scheduled return to `90°` safe position) over local HTTP to the standalone Virtual Microcontroller:

| Channel | Mapped Example Rule | Dispatched | Acknowledged | Failed / Unknown | Dropped / Replaced / Coalesced / Cancelled | Observed Angle Range | Avg Latency (ms) | Feedback State |
|---|---|---:|---:|---:|---:|---|---:|---|
| **CH 1** | `[EXAMPLE] Rose Gift -> Servo 1` | **12** | **12** | 0 / 0 | 0 / 0 / 0 / 0 | `90.0°–140.0°` | 37.111 | `simulated_acknowledged` |
| **CH 2** | `[EXAMPLE] Finger Heart (5+)` | 0 | 0 | 0 / 0 | 0 / 0 / 0 / 0 | Idle | — | `unknown` (idle) |
| **CH 3** | `[EXAMPLE] Ice Cream Streak End` | 0 | 0 | 0 / 0 | 0 / 0 / 0 / 0 | Idle | — | `unknown` (idle) |
| **CH 4** | `[EXAMPLE] Galaxy Multi-Servo` | 0 | 0 | 0 / 0 | 0 / 0 / 0 / 0 | Idle | — | `unknown` (idle) |
| **CH 5** | `[EXAMPLE] Like Batch (15+)` | **54** | **54** | 0 / 0 | 0 / 0 / 0 / 0 | `90.0°–130.0°` | 34.996 | `simulated_acknowledged` |
| **CH 6** | `[EXAMPLE] Comment '!wave'` | 0 | 0 | 0 / 0 | 0 / 0 / 0 / 0 | Idle | — | `unknown` (idle) |
| **CH 7** | `[EXAMPLE] Follow -> Servo 7` | **4** | **4** | 0 / 0 | 0 / 0 / 0 / 0 | `90.0°–145.0°` | 33.653 | `simulated_acknowledged` |
| **CH 8** | `[EXAMPLE] Share -> Servo 8` | **2** | **2** | 0 / 0 | 0 / 0 / 0 / 0 | `40.0°–90.0°` | 36.655 | `simulated_acknowledged` |
| **Total** | — | **72** | **72** | **0 / 0** | **0 / 0 / 0 / 0** | — | — | **Virtual MCU only** |

### Four-Way Command Reconciliation Cross-Check

| Subsystem | Observed Count |
|---|---:|
| Backend `command_reconciliation` (`created` / `acknowledged` / `unaccounted`) | **`72` / `72` / `0`** (`reconciled = true` on `21/21` samples) |
| SQLite `command_logs` (`status = "completed"`) | **`72`** |
| Sum of 8 Independent Channel Counters (`12 + 54 + 4 + 2`) | **`72`** |
| Standalone Virtual MCU (`/api/v1/status` `stats.total_received`) | **`72`** (`0` duplicates, `0` errors, `0` dropped) |

---

## 5. Processing Latency, Duplicates, & Resource Stability

### Measured Software Pipeline Latencies (Live Stream → Local Virtual MCU)
*(Excludes TikTok internet CDN propagation delay and physical mechanical servo travel; includes Virtual MCU's configured `25 ms` simulated movement response time over local HTTP.)*

| Pipeline Stage | Samples | p50 (ms) | p95 (ms) | p99 (ms) | Avg (ms) | Max (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Event normalization (`TikTokLive` v7 protobuf → `NormalizedEvent`) | 226 | **0.044** | 0.098 | 0.138 | 0.047 | 0.152 |
| Rule evaluation (indexed O(1) lookup + cooldown check) | 220 | **0.006** | 0.017 | 0.028 | 0.010 | 0.443 |
| Servo channel queue wait | 72 | **0.023** | 0.309 | 2.683 | 0.151 | 2.683 |
| Command dispatch (local HTTP → Virtual MCU) | 72 | **33.090** | 43.577 | 48.987 | 35.389 | 48.987 |
| Device acknowledgement | 72 | **33.028** | 43.518 | 48.881 | 35.320 | 48.881 |
| End-to-end software pipeline (receive → first servo ACK) | 36 | **38.605** | 43.994 | 44.401 | 38.009 | 44.401 |

### Duplicate Event Audit & Real-World WebCast Finding
- Exactly **`6` duplicate events** occurred during the entire 7m 50s run—all `CommentEvent` packets arriving `0.234–0.235 s` after `ConnectEvent`.
- **Root Cause (Expected Upstream TikTok Behavior):** On connection startup, TikTok's WebCast HTTP bootstrap returns recent chat history and the initial WebSocket frame immediately re-delivers the same 6 messages with identical `common.msg_id`. LivePulse's `TTLDeduplicator` (`live|comment|<msg_id>`) intercepted all 6 duplicates before rule evaluation, and `0` duplicates occurred over the remaining `469.7 s`.
- **Unexpected / Malformed Payloads:** `0` normalization failures, `0` unhandled exceptions, `0` warnings/errors in `livepulse.log`.

### Memory, CPU, & SQLite Stability (21 Samples Over 300s Monitor Window)
- **Memory RSS:** `103.32 MB` start → `97.06 MB` end (**`-6.26 MB` net change**, min `96.98 MB`, max `103.69 MB`, flatline at `97.0 MB` across the final 135 seconds — **no memory leak**).
- **CPU Utilization:** `1.16%` average (`0.2%–5.4%` range).
- **SQLite Storage:** Auto-checkpointed cleanly in WAL mode (`848.1 KB` peak pre-checkpoint → `411.2 KB` during run → `160.1 KB` post-checkpoint), **`0` DB errors**, **`0` dropped writes**.

---

## 6. Live Dashboard Screenshots (Captured While Connected LIVE)

Both screenshots were captured directly from the isolated live session (`http://127.0.0.1:8089`) while actively connected to `@caothulienquan.official` (Room `7717543037160737537`). Neither screen displays viewer usernames or chat content:

### Overview — Live Mode, Diagnostics, Reconciliation, & Real Latencies
![LivePulse Phase 10 Live Overview](evidence/Phase10-Live-Overview.png)

### 8-Servo Control — Real Live Actuations Across CH 1, CH 5, CH 7, CH 8 (Virtual MCU)
![LivePulse Phase 10 Live Servo Control](evidence/Phase10-Live-Servo-Control.png)

---

## 7. Updated Acceptance Matrix (Post-Phase 10)

| Acceptance Area | Status | Basis |
|---|---|---|
| Live TikTok LIVE connection & stability (`TikTokLive` v7.0.1) | **VALIDATED LIVE** | `470.02 s` continuous passive session on `@caothulienquan.official` (`0` drops/errors). |
| Real LIVE event ingestion (`like`, `comment`, `follow`, `share`, `connect`) | **VALIDATED LIVE** | `211` non-gift live events + `6` handshake duplicate comments properly deduplicated. |
| Real LIVE gift & cumulative streak processing (`on_increment` + `repeat_end` suppression) | **VALIDATED LIVE** | `15` real gift packets (`7` streaks, `3` gift types incl. real 2-Rose cumulative streak) → `6` exact actuations, `0` double-counts. |
| `on_complete` / `on_threshold` / multi-servo gift rules & `live_end` | **VALIDATED SYNTHETICALLY (Not Observed Live)** | Did not occur organically during the 7m 50s gaming broadcast; covered by 47 automated pytest tests. |
| Independent 8-servo execution & closed-form accounting over local network | **VALIDATED (Live Events → Virtual MCU)** | `72` created = `72` ack = `72` Virtual MCU received (`unaccounted = 0`, 4 active + 4 idle channels). |
| Physical 8-servo microcontroller, PSU, firmware WDT & hardware E-STOP | **PENDING CLIENT HARDWARE** | No physical microcontroller or physical servos connected during Phase 10. |
| Target-host 1h / 8h / 12h endurance soak | **PENDING OPERATOR RUN** | Harness verified (`30.25 s` smoke soak + `7m 50s` live run); full multi-hour soak remains pending on target PC. |
