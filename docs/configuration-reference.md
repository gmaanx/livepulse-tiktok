# LivePulse Configuration Reference

LivePulse validates all configuration strictly via Pydantic (`backend/models/config.py`) before activation. Changes made via the **Settings** or **Event Mapping** UI—or via `PUT /api/config` and `POST /api/config/import`—are persisted to SQLite and **hot-reloaded immediately without restarting**.

> **Important:** `configs/example_config.json` contains **example rules and conservative default safety bounds**, not confirmed client hardware specifications.

## Environment Variables (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `LIVEPULSE_HOST` | `127.0.0.1` | Bind host for backend HTTP/WS server (keep localhost unless LAN access is explicitly secured) |
| `LIVEPULSE_PORT` | `8000` | Backend HTTP/WS port |
| `LIVEPULSE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `LIVEPULSE_DATA_DIR` | `data` | Directory holding `livepulse.db` (SQLite WAL database) |
| `LIVEPULSE_LOG_DIR` | `logs` | Directory holding rotating JSON logs (`livepulse.log`, 5 MB × 5 backups) |
| `LIVEPULSE_CONFIG_PATH` | `configs/example_config.json` | Seed configuration loaded when SQLite has no stored configuration |
| `LIVEPULSE_TIKTOK_SIGN_API_KEY` | `""` | Optional EulerStream signing API key for higher TikTokLive rate limits |

## JSON Schema Reference

### `tiktok`
- `username` (`string`): Target TikTok creator handle (without `@`).
- `auto_connect` (`bool`, default `false`): Connect automatically on startup.
- `reconnect_base_delay_s` (`float`, `0.5..60.0`, default `2.0`): Initial exponential backoff delay.
- `reconnect_max_delay_s` (`float`, `2.0..600.0`, default `60.0`): Maximum backoff cap (jittered ±25%).
- `reconnect_max_attempts` (`int`, `0..1000`, default `0`): `0` = retry indefinitely for transient/offline errors.
- `sign_api_key` (`string`): Optional EulerStream signing key.

### `transport`
- `protocol`: `"http"` | `"websocket"` | `"mqtt"`.
- `host` / `port`: Local IP and port for HTTP or WebSocket microcontroller endpoint.
- `auth_token`: Shared secret sent via `Authorization: Bearer` / `X-LivePulse-Token` (HTTP/WS) or payload `auth_token` (MQTT).
- `timeout_ms` (`100..30000`, default `2000`): Per-command and heartbeat timeout.
- `heartbeat_interval_ms` (`500..60000`, default `3000`): Device health polling interval.
- `device_supports_idempotency` (`bool`, default `false`): **Safety-critical.** Automatic movement retries on timeout are strictly disabled unless BOTH this flag AND the device's reported `capabilities.supports_idempotency` are `true`.
- `max_retries` (`0..5`, default `2`) & `retry_backoff_ms` (`50..10000`, default `250`).
- `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password`, `mqtt_topic_prefix`, `mqtt_qos` (`0` or `1`).

### `safety`
- `global_min_angle` / `global_max_angle`: Conservative defaults `15.0°` – `165.0°`. Every channel limit must sit inside global bounds.
- `min_movement_duration_ms` / `max_movement_duration_ms`: Defaults `150 ms` – `5000 ms`.
- `max_commands_per_second_per_servo` (default `4.0`) & `max_commands_per_second_global` (default `20.0`).
- `default_cooldown_ms` (default `500`): Minimum cooldown between commands per servo (`max(default_cooldown_ms, channel.cooldown_ms)`).
- `command_ttl_ms` (default `3000`): Stale command expiration window.
- `max_simultaneous_moving_servos` (`1..8`, conservative default `2`): Prevents brownouts/over-current from moving all 8 servos simultaneously until power supply specs are confirmed.
- `power_budget_enabled` (`bool`, default `true`) & `max_power_budget_ma` (default `1200`): Tracks sum of active moving servos' `estimated_current_ma`.
- `move_to_safe_on_reset` (`bool`, default `true`): Moves channels to `safe_angle` on manual E-STOP reset.
- `clear_queues_on_disconnect` (`bool`, default `true`): Drops queued commands if the microcontroller disconnects.
- `allow_stale_replay_on_reconnect`: **Hard safety invariant (`false`)**; validation rejects `true`.

### `streak`
- `expiration_seconds` (`0.5..120.0`, default `5.0`): Quiet timeout before finalizing an interrupted streak.
- `dedup_ttl_seconds` (`1.0..3600.0`, default `60.0`) & `dedup_max_entries` (default `20000`).
- `default_policy`: `"on_complete"` | `"on_increment"` | `"on_threshold"`.
- `flush_on_disconnect` (`bool`, default `false`): When `false`, unfinished streaks are tombstoned on disconnect so post-reconnect replays cannot double-fire.

### `servos` (8 required channels: `1..8`)
Each entry configures `channel`, `label`, `min_angle`, `max_angle`, `safe_angle`, `cooldown_ms`, `max_queue_size` (`1..256`), `queue_policy` (`fifo` | `drop_newest` | `replace_pending` | `coalesce`), and `estimated_current_ma`.

### `rules`
Each rule supports `id`, `name`, `description`, `is_example`, `enabled`, `event_type`, `gift_id`, `gift_name`, `comment_contains`, `quantity_threshold`, `streak_policy`, `target_channel`, `target_angle`, `movement_duration_ms`, `hold_duration_ms`, `return_angle`, optional multi-servo `actions[]`, `cooldown_ms`, and `priority` (higher wins conflicts on the same channel).
