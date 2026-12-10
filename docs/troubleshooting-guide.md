# LivePulse Troubleshooting Guide

## 1. Microcontroller Shows `MCU OFFLINE`

- **Verify the Virtual MCU (or physical device) is running:**
  ```powershell
  .\.venv\Scripts\python.exe -m simulator.virtual_mcu --host 127.0.0.1 --port 9001
  ```
- **Verify Auth Token Match:** Ensure `transport.auth_token` in Settings matches `--token` / `SIMULATOR_AUTH_TOKEN` (default `livepulse-local-dev-token`). HTTP `401` errors appear in **Overview -> Microcontroller Link -> Transport error**.
- **Verify Protocol Match:** If Settings is set to `MQTT`, ensure an MQTT broker (`simulator/mqtt_test_broker.py` or Mosquitto) is running AND the virtual MCU was started with `--mqtt`.
- **Check Windows Firewall:** If connecting to a physical ESP32/RPi on LAN (`192.168.x.x`), ensure local LAN traffic on your chosen port is allowed.

## 2. TikTok LIVE Connection Errors

| Error Code | Meaning | Action |
|---|---|---|
| `invalid_username` | Handle contains spaces/symbols or is <2 chars | Enter username without `@` (letters, numbers, `.`, `_`). |
| `user_not_found` | TikTok handle does not exist | Double-check spelling on TikTok. |
| `stream_offline` | Creator is not currently broadcasting LIVE | LivePulse stays in `OFFLINE` and retries with exponential backoff; connect when the stream goes live. |
| `rate_limited` | EulerStream signing service throttled anonymous requests | Configure an EulerStream API key in **Settings -> TikTok LIVE Source** or wait for backoff recovery. |
| `platform_access_restricted` | Room is age-restricted, private, or blocked by TikTok | LivePulse respects platform restrictions and does not bypass them; test with an authorized public LIVE room. |
| `connector_incompatible` | Installed `TikTokLive` package is outdated or broken | Reinstall pinned dependencies: `.\.venv\Scripts\pip.exe install -r requirements.txt`. |

## 3. Servo Commands Are Rejected (`422`) or Dropped

- **Emergency Stop Active:** Check the red top banner; click **Manual Reset & Home** after confirming the area is clear.
- **Angle Out of Safe Bounds:** Default conservative bounds are `15°–165°`. Any angle outside `[min_angle, max_angle]` is rejected.
- **Channel Cooldown or Rate Cap:** Wait for the per-channel cooldown (`default_cooldown_ms`) or adjust limits in Settings after verifying physical servo thermal/mechanical capacity.
- **Queue Overflow:** Under heavy event bursts, bounded queues drop/replace/coalesce excess commands by design (`fifo`, `drop_newest`, `replace_pending`, `coalesce`) to protect memory and avoid stale lag.
- **Simultaneous / Power Budget Limit:** Default `max_simultaneous_moving_servos=2` and `max_power_budget_ma=1200` serialize extra servos cleanly. Increase only after verifying your external servo PSU rating.

## 4. Simulation Lab Returns `409 Conflict`

Simulation Lab endpoints are intentionally locked while a LIVE TikTok session is active (`connected`, `connecting`, or `reconnecting`). Disconnect the live stream first to preserve strict LIVE vs. SIMULATION separation.

## 5. Inspecting Structured Logs

Rotating JSON logs are written to `logs/livepulse.log` (5 MB max per file, 5 backups). Event and command audit history is stored in SQLite WAL database `data/livepulse.db`.
