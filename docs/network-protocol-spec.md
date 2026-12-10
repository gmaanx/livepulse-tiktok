# LivePulse Local Network Protocol Specification (v1)

This document defines the canonical communication contract between LivePulse and a local-network 8-servo microcontroller across **HTTP**, **WebSocket**, and **MQTT** transports.

## 1. Canonical Command Payload

Every servo command sent over any transport carries these exact fields:

```json
{
  "command_id": "a7b4f1c2-8c53-4c11-9433-14b2f0b12a09",
  "channel": 1,
  "target_angle": 140.0,
  "movement_duration_ms": 350,
  "timestamp": 1765350123.452109,
  "expires_at": 1765350126.452109
}
```

| Field | Type | Constraints | Description |
|---|---|---|---|
| `command_id` | string (UUIDv4) | Required, unique | Used for ACK correlation and firmware-side idempotent deduplication |
| `channel` | integer | `1..8` | Logical servo channel index |
| `target_angle` | number (float) | `0.0..180.0` | Requested angle in degrees (pre-validated by SafetyController) |
| `movement_duration_ms` | integer | `50..30000` | Target ramp duration in milliseconds |
| `timestamp` | number (float) | Unix epoch seconds (UTC) | Command creation time |
| `expires_at` | number (float) | Unix epoch seconds (UTC) | Stale expiration deadline; device must reject if expired |

## 2. Canonical Command Acknowledgement Payload

```json
{
  "command_id": "a7b4f1c2-8c53-4c11-9433-14b2f0b12a09",
  "channel": 1,
  "status": "completed",
  "acknowledged_angle": 140.0,
  "physically_verified": false,
  "simulated": false,
  "device_timestamp": 1765350123.481201,
  "message": "Servo ch 1 moved to 140.0 deg",
  "error_code": null
}
```

- `status`: `"accepted"` | `"completed"` | `"duplicate"` | `"rejected"` | `"error"`.
- `physically_verified`: MUST be `false` for open-loop RC servos and for the virtual simulator; set `true` ONLY when physical position sensor feedback confirms the angle.
- `simulated`: `true` for the Virtual Microcontroller Simulator; `false` for real hardware.

## 3. Canonical Heartbeat / Capabilities Response

```json
{
  "device_id": "esp32-servo-01",
  "firmware_version": "1.0.0",
  "simulated": false,
  "physically_verified": false,
  "emergency_stopped": false,
  "uptime_seconds": 1482.4,
  "capabilities": {
    "supports_ack": true,
    "supports_heartbeat": true,
    "supports_idempotency": true,
    "supports_emergency_stop": true,
    "supports_physical_feedback": false,
    "channels": 8,
    "simulated": false
  },
  "timestamp": 1765350125.002
}
```

## 4. Transport Bindings

### 4.1 HTTP REST Transport
- **Authentication:** `Authorization: Bearer <auth_token>` and `X-LivePulse-Token: <auth_token>` headers.
- `GET /api/v1/heartbeat` -> returns Heartbeat/Capabilities JSON (`200 OK`, `401` on bad token, `503` if offline).
- `POST /api/v1/command` -> body = Canonical Command Payload; returns Command Acknowledgement JSON.
- `POST /api/v1/estop` -> body `{"reason": "...", "timestamp": ...}`; returns `{"status": "stopped", "emergency_stopped": true}`.
- `GET /api/v1/status` -> returns extended status including per-channel states.
- `GET /api/v1/history` -> (Virtual MCU) returns recent command audit history.

### 4.2 WebSocket Transport
- **Endpoint:** `ws://<host>:<port>/ws/device?token=<auth_token>` (also sends `Authorization` and `X-LivePulse-Token` headers).
- **Command Frame (Client -> Device):** `{"type": "command", ...Canonical Command Payload}`
- **ACK Frame (Device -> Client):** `{"type": "ack", ...Canonical ACK Payload}`
- **Heartbeat Frame (Client -> Device):** `{"type": "heartbeat", "request_id": "<uuid>", "timestamp": ...}`
- **Heartbeat ACK (Device -> Client):** `{"type": "heartbeat_ack", "request_id": "<uuid>", ...Heartbeat Payload}`
- **E-STOP Frame (Client -> Device):** `{"type": "estop", "reason": "...", "timestamp": ...}`

### 4.3 MQTT Transport
Default topic prefix: `livepulse/mcu-01` (configurable).
- **Publish Command:** `<prefix>/command` (QoS 1, payload includes `auth_token` if configured)
- **Subscribe ACK:** `<prefix>/ack` (QoS 1, correlated by `command_id`)
- **Publish E-STOP:** `<prefix>/estop` (QoS 1)
- **Publish Heartbeat Req:** `<prefix>/heartbeat/req` (QoS 0, includes `request_id`)
- **Subscribe Heartbeat Res:** `<prefix>/heartbeat/res` (QoS 0, correlated by `request_id`)

## 5. Safe Retry Contract

LivePulse enforces a strict safety invariant:
- **Unknown execution outcome + no device idempotency -> ZERO automatic retries.**
- Bounded retries (`max_retries` with linear backoff) are executed **only** when both `transport.device_supports_idempotency == true` AND `capabilities.supports_idempotency == true`, reusing the exact same `command_id` and aborting immediately if `expires_at` has passed.
