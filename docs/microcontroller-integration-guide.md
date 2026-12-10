# Microcontroller Integration Guide

LivePulse separates software automation from physical actuation through a clean local-network adapter boundary (`HTTP`, `WebSocket`, or `MQTT`). This guide helps your firmware engineer or hardware vendor integrate an ESP32, ESP8266, Raspberry Pi Pico W, Arduino + Ethernet/Wi-Fi, or Raspberry Pi controller driving 8 servos (e.g., via a PCA9685 16-channel PWM driver).

## 1. Selecting a Transport Protocol

Choose the transport after confirming your microcontroller's RAM, networking stack, and local network topology:

| Transport | Best For | Pros | Considerations |
|---|---|---|---|
| **HTTP REST** (default) | ESP32 / Pico W / RPi on LAN | Simplest firmware; stateless per request; easy `curl` debugging; persistent HTTP keep-alive supported | Slightly higher framing overhead per command than persistent WS/MQTT |
| **WebSocket** | ESP32 / RPi needing lowest latency | Persistent full-duplex TCP socket; bidirectional async ACKs & heartbeats; lowest local jitter | Firmware must manage socket reconnects and JSON framing cleanly |
| **MQTT** | Multi-device setups or existing Mosquitto LAN broker | Decoupled pub/sub; built-in QoS 1 broker delivery; clean topic hierarchy | Requires running a local MQTT broker (e.g., Mosquitto) |

## 2. Recommended Hardware Architecture (8 Servos)

- **PWM Driver:** Dedicated **PCA9685 I2C 16-channel 12-bit PWM controller** (prevents software PWM jitter on Wi-Fi-enabled MCUs like ESP32).
- **Power Supply:** Dedicated **external 5V–6V regulated power rail** sized for peak stall current of the simultaneously moving servos (NEVER power 8 servos from a microcontroller's USB 5V pin!).
  - Example: 8 × MG996R servos can draw 1.5A–2.5A *each* at stall. Keep `max_simultaneous_moving_servos` conservative (default `2`) and `max_power_budget_ma` calibrated to your real PSU rating.
- **Electrical Protection:** Bulk decoupling capacitor (e.g., 1000 µF–2200 µF across servo rail), common ground between MCU and servo PSU, inline fuse or current-limited PSU, and a **hardware emergency stop switch** cutting servo power directly.

## 3. Mandatory Firmware-Side Safety Requirements

Software checks in LivePulse do **not** replace firmware safety:
1. **Hardware/Firmware Watchdog Timer (WDT):** If no heartbeat or valid frame arrives within your safe timeout window, detach PWM outputs or move servos to mechanical neutral.
2. **Firmware Angle & Pulse-Width Clamping:** Hard-code mechanical min/max microsecond limits (`e.g. 600–2400 µs`) in firmware so malformed packets cannot drive a servo into a mechanical end-stop.
3. **Command ID Deduplication (Idempotency):** Maintain a small ring buffer (e.g., last 64–256 `command_id` strings). If a duplicate `command_id` arrives, return `status: "duplicate"` without re-actuating. Set `capabilities.supports_idempotency = true` in heartbeat responses **only** if implemented.
4. **Command Expiration Check:** Reject commands where `device_time >= expires_at` (if clock-synced via NTP) or whose age exceeds your freshness window.
5. **Honest Position Reporting:** Only set `physically_verified: true` in command ACKs if your hardware actually reads an independent physical sensor (potentiometer/encoder). Standard 3-wire RC servos are open-loop and must report `physically_verified: false`.

## 4. Minimal ESP32 Reference Handler Flow (HTTP Pseudocode)

```cpp
// POST /api/v1/command
// Verify Header: X-LivePulse-Token == CONFIGURED_TOKEN
// Parse JSON: { command_id, channel (1..8), target_angle (0..180), movement_duration_ms, timestamp, expires_at }
// 1. If emergency_stopped -> return HTTP 200 { status: "rejected", error_code: "estop_active" }
// 2. If seen_command_ids.contains(command_id) -> return { status: "duplicate", ... }
// 3. Clamp target_angle to firmware mechanical limits [FW_MIN[ch], FW_MAX[ch]]
// 4. Schedule smooth ramp on PCA9685 channel over movement_duration_ms
// 5. Record command_id in ring buffer
// 6. Return JSON ACK with simulated: false, physically_verified: false (unless encoder present)
```

## 5. Switching LivePulse from Virtual MCU to Physical Hardware

1. Flash firmware implementing the contract in [network-protocol-spec.md](network-protocol-spec.md).
2. Connect the microcontroller to your local LAN (assign a static DHCP lease, e.g. `192.168.1.50`).
3. Open **Settings -> Local Network Microcontroller Transport** in LivePulse:
   - Select `HTTP`, `WebSocket`, or `MQTT`.
   - Enter the microcontroller's LAN IP, port, and matching `auth_token`.
   - Enable `device_supports_idempotency` **only** if your firmware implements `command_id` deduplication.
   - Click **Save & Apply Changes**.
4. Click **Heartbeat** on the Overview tab and verify the badge changes from `SIMULATED MCU` to `HARDWARE MCU`.
5. Test one servo at a time at low range before enabling live rules.
