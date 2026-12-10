# LivePulse Troubleshooting Guide

## 0. First Step: Run Connection & Readiness Diagnostics

Before digging into logs, open the dashboard **Overview** tab and click **Run Diagnostics** (or request `GET http://127.0.0.1:8000/api/diagnostics`). LivePulse checks 6 layers in one pass:
1. Microcontroller link & capability discovery (`simulated` vs. physical hardware)
2. Command retry / idempotency policy alignment
3. Position verification mode (`open-loop` vs. physical sensor feedback)
4. `TikTokLive` connector version & username validity
5. Configuration hygiene (active `[EXAMPLE]` rules or default dev token)
6. SQLite storage health & closed-form command accounting (`unaccounted == 0`)

---

## 1. Microcontroller Shows `MCU OFFLINE`

- **Verify the Virtual MCU (or physical device) is running:**
  ```powershell
  .\.venv\Scripts\python.exe -m simulator.virtual_mcu --host 127.0.0.1 --port 9001
  ```
- **Verify Auth Token Match:** Ensure `transport.auth_token` in **Settings** matches `--token` / `SIMULATOR_AUTH_TOKEN` (default `livepulse-local-dev-token`). HTTP `401`/`403` errors appear cleanly in **Overview → Microcontroller Link** and **Run Diagnostics**.
- **Check Host Format:** Enter **only** an IP address or hostname (for example `127.0.0.1` or `192.168.1.50`) — do not paste `http://` or `/api/...` paths.
- **Verify Protocol Match:** If Settings is set to `MQTT`, ensure an MQTT broker (`simulator/mqtt_test_broker.py` or Mosquitto) is running AND the Virtual MCU was started with `--mqtt`.
- **Check Windows Firewall:** If connecting to a physical ESP32/RPi on LAN (`192.168.x.x`), ensure private LAN traffic on your chosen port is allowed.

---

## 2. Port Already in Use on Windows (`Errno 10048`)

If another local application already occupies port `8000` (backend) or `9001` (Virtual MCU), `scripts/start-backend.ps1` and `scripts/start-all.ps1` detect the conflict before starting and print the conflicting process name and PID.
- Close the conflicting service, **or** launch LivePulse on an alternate port:
  ```powershell
  .\scripts\start-backend.ps1 -Port 8088
  ```
- Then open `http://127.0.0.1:8088` in your browser.

---

## 3. Command Shows `EXECUTION_UNKNOWN`

`EXECUTION_UNKNOWN` means bytes were transmitted (or the link dropped / timed out / returned malformed data) after LivePulse sent the command, so LivePulse **cannot confirm whether the physical servo moved**.
- **Why LivePulse did NOT auto-retry:** Blindly retrying a physical move without verified device-side `command_id` idempotency can cause dangerous double actuation.
- **What to do:**
  1. Visually verify the physical servo position and mechanical clearance.
  2. Click **Run Diagnostics** to check link health and latency.
  3. If your microcontroller firmware implements `command_id` deduplication AND advertises `supports_idempotency: true` in heartbeat, enable **Device Supports Idempotency** in **Settings** to allow bounded safe retries.
  4. If the error mentions `invalid_device_response`, check your microcontroller firmware JSON formatting (`status` must be one of `accepted`, `completed`, `duplicate`, `rejected`, `error`; `acknowledged_angle` must be within `0..180`).

---

## 4. Pending Commands Cancelled After Device Reboot or Disconnect

If your microcontroller disconnects mid-flight or reboots between heartbeats (`uptime_seconds` drops by `> 2.0 s`), LivePulse intentionally:
- Clears all pending commands in the 8 servo queues (`CANCELLED`)
- Advances the stale replay guard so pre-disconnect / pre-reboot commands are rejected (`EXPIRED`)
- Never replays stale physical movements automatically after reconnection or backend restart

This is expected safety behavior. Fresh events arriving after link recovery execute normally.

---

## 5. TikTok LIVE Connection Errors

| Error Code | Meaning | Action |
|---|---|---|
| `invalid_username` | Handle contains spaces/symbols or is <2 chars | Enter username without `@` (2–24 letters, numbers, `.`, `_`). |
| `user_not_found` | TikTok handle does not exist | Double-check spelling on TikTok. |
| `stream_offline` | Creator is not currently broadcasting LIVE | LivePulse stays in `OFFLINE` and retries with exponential backoff; connect when the stream goes live. |
| `rate_limited` | EulerStream signing service throttled anonymous requests | Configure an EulerStream API key in **Settings → TikTok LIVE Source** or wait for backoff recovery. |
| `platform_access_restricted` | Room is age-restricted, private, or blocked by TikTok | LivePulse respects platform restrictions and never bypasses them; test with an authorized public LIVE room. |
| `connector_incompatibility` | Installed `TikTokLive` package is outdated or broken | Reinstall pinned dependencies: `.\.venv\Scripts\pip.exe install -r requirements.txt`. |

---

## 6. Why Did an Interaction Not Move a Servo?

Check **Event Monitor** (now updated live with final command statuses) and **Overview → Command Lifecycle Reconciliation**:
- **`unmatched`:** No enabled rule matched the event type, gift name/ID, keyword, or quantity threshold.
- **`streaking`:** Gift is mid-streak and the rule uses `on_complete` (waits until streak ends or expires).
- **`duplicate` / `dropped`:** Duplicate or out-of-order late TikTok packet safely suppressed.
- **`rejected` (`rejected_safety`):** Blocked by E-STOP, angle/duration limits (`15°–165°`, `150–5000 ms`), cooldown, rate cap, or simultaneous power budget.
- **`dropped` (`dropped_queue`) / `replaced` / `coalesced`:** Bounded per-channel queue policy absorbed an event burst cleanly without blocking other channels.
- **`expired`:** Command exceeded `command_ttl_ms` (default `3000 ms`) while queued or after reconnect.

---

## 7. Recovering From a Bad Configuration Change

Every configuration update automatically saves a pre-change backup in SQLite (up to 25 snapshots).
1. Open **Settings → Configuration Backups & Restore**.
2. Locate the last known-good snapshot and click **Restore**.
3. LivePulse validates and hot-reloads the restored configuration immediately without restarting.
4. *(Secret Preservation Note)* `GET /api/config` masks tokens with `__LIVEPULSE_SECRET_UNCHANGED__`. Leave masked fields untouched in Settings to keep your existing tokens intact.

---

## 8. Simulation Lab Returns `409 Conflict` or `403 Forbidden`

- **`409 Conflict`:** Simulation Lab is intentionally locked while a LIVE TikTok session is active (`connected`, `connecting`, or `reconnecting`). Disconnect the live stream first to preserve strict LIVE vs. SIMULATION separation.
- **`403 Forbidden` on `/api/sim/mcu-faults`:** The simulator fault-injection proxy is restricted to loopback and private LAN hosts (`127.0.0.1`, RFC1918, `.local`) to prevent SSRF against external hosts.

---

## 9. Inspecting Structured Logs & Database Footprint

- Rotating JSON logs are written to `logs/livepulse.log` (5 MB max per file, 5 backups).
- Event history, command audit logs, and config backups are stored in SQLite WAL database `data/livepulse.db` with bounded retention on both `event_logs` and `command_logs` plus automatic WAL truncation (`PRAGMA wal_checkpoint(TRUNCATE)`).
