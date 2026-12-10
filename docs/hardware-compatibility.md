# LivePulse — Hardware Compatibility & Microcontroller Integration Guide

> **Scope Boundary Notice:** LivePulse is delivered as **software-only** (Python backend, local network adapters, React dashboard, and standalone Virtual Microcontroller). Custom microcontroller firmware authoring, PCB design, servo power-supply sizing, and mechanical enclosure fabrication are **outside the agreed software scope** unless separately approved by the client.
>
> **Unverified Reference Code Notice:** The minimal firmware snippets in Section 4 are **reference integration templates only** and remain **UNVERIFIED until compiled, flashed, and bench-tested on the client's physical hardware**.

---

## 1. Device Capability Discovery & Configuration Workflow

LivePulse never hardcodes assumptions about your microcontroller's firmware features. On initial connect and every heartbeat interval (`transport.heartbeat_interval_ms`), LivePulse queries the microcontroller and inspects its `capabilities` object:

```json
{
  "device_id": "esp32-rig-01",
  "firmware_version": "1.0.0",
  "simulated": false,
  "emergency_stopped": false,
  "uptime_seconds": 142.6,
  "capabilities": {
    "supports_ack": true,
    "supports_heartbeat": true,
    "supports_idempotency": false,
    "supports_emergency_stop": true,
    "supports_physical_feedback": false,
    "channels": 8
  }
}
```

How LivePulse automatically adapts to discovered capabilities:

| Discovered Field | Behavior in LivePulse |
|---|---|
| `simulated: true` | Dashboard labels all servo feedback `SIMULATED ACK` and rejects any `physically_verified: true` claim. |
| `supports_idempotency: false` | **Automatic movement retries are forcibly disabled** even if enabled in Settings—preventing blind double-movements after network timeouts. |
| `supports_idempotency: true` | Bounded retries (`max_retries`) activate ONLY if Settings ALSO enables `device_supports_idempotency`, relying on firmware `command_id` deduplication. |
| `supports_physical_feedback: false` | Servo position is reported honestly as `CONTROLLER ACK (open-loop)` — never `PHYSICALLY VERIFIED`. |
| `supports_physical_feedback: true` | Only allowed when `simulated == false` and hardware actually reads an encoder/potentiometer/smart-servo feedback register. |
| `uptime_seconds` rollback | If `uptime_seconds` decreases by `> 2.0s` between heartbeats, LivePulse detects a microcontroller reboot, clears all pending queues, and blocks pre-reboot stale commands. |

---

## 2. Microcontroller Platform Compatibility Matrix

LivePulse communicates over standard local-network protocols (`HTTP`, `WebSocket`, or `MQTT`) defined in [`docs/network-protocol-spec.md`](network-protocol-spec.md). Any LAN-capable microcontroller implementing one of these transports can integrate without modifying LivePulse's core backend:

| Platform | Recommended Transport | 8-Servo PWM Capability | RAM / JSON Headroom | Suitability & Notes |
|---|---|---|---|---|
| **ESP32 (WROOM / S3 / Ethernet WT32-ETH01)** | **WebSocket** or **HTTP** (or MQTT) | 8 hardware LEDC PWM channels native, OR **PCA9685** I2C 16-ch driver | **High** (320–520 KB SRAM) | **Top recommendation.** Native Wi-Fi (or PoE Ethernet on WT32-ETH01), easy JSON parsing (`ArduinoJson`), fast WebSocket RTT, hardware watchdog (`esp_task_wdt`). |
| **Raspberry Pi 3/4/5 / Zero 2 W** | **WebSocket**, **HTTP**, or **MQTT** | Use **PCA9685** I2C servo HAT (Linux software PWM jitters) | **Very High** (512 MB–8 GB) | Easiest prototyping: can run Python/FastAPI directly on the Pi talking to a PCA9685 board. Wired Ethernet available on Pi 3/4/5. |
| **Raspberry Pi Pico W (RP2040)** | **HTTP** or **MQTT** | 16 hardware PWM slices native (or PCA9685) | **Medium** (264 KB SRAM) | Solid low-cost option via MicroPython or C++ Pico SDK; HTTP REST or MQTT is simplest to stabilize. |
| **ESP8266 (NodeMCU / Wemos D1 Mini)** | **HTTP** or **MQTT** | **Use PCA9685** (Wi-Fi interrupts cause jitter on >4 software PWM pins) | **Tight** (~40 KB free heap) | Viable ONLY with an external PCA9685 I2C servo driver and lean JSON payloads; avoid large TLS stacks or deep dedup caches in RAM. |
| **Arduino Uno / Nano + Ethernet/Wi-Fi Shield** | **Not recommended directly** | Timer conflicts + tiny RAM (2 KB SRAM on Uno) | **Insufficient** (2 KB SRAM) | Uno/Nano cannot reliably parse JSON + TCP + 8 servos simultaneously. Use **Arduino Mega 2560 + W5500 Ethernet** (8 KB SRAM) with minimal HTTP parsing, OR use an ESP32/Pi instead. |
| **Arduino Giga R1 / Portenta / Nano ESP32** | **HTTP** or **WebSocket** | Adequate hardware timers or PCA9685 | **High** | Modern 32-bit Arduino boards behave similarly to ESP32 and integrate cleanly over LAN. |

### Recommended Hardware Bill-of-Materials Pattern (Client Reference Only)
- **Controller:** ESP32 DevKit (or WT32-ETH01 for wired Ethernet stability during live streams).
- **Servo Driver:** **Adafruit / NXP PCA9685** 16-channel 12-bit I2C PWM controller (eliminates Wi-Fi interrupt jitter and cleanly isolates servo V+ from MCU 3.3V logic).
- **Power Supply:** Dedicated **5V or 6V DC external power supply** sized for peak simultaneous stall current (e.g., 5V 10A+ for 8× MG996R, or 5V 5A for 8× SG90) with common `GND` tied to the MCU, inline fuse, and bulk decoupling capacitor (1000 µF across V+/GND).
- **Physical Safety:** Hardwired latched **Emergency Stop toggle/mushroom switch** in series with the servo V+ supply rail (independent of Wi-Fi and host PC).

---

## 3. Mandatory Firmware Requirements Checklist

Before connecting a physical microcontroller to LivePulse, the client's firmware developer should verify:

1. **Authentication:** Reject requests lacking the configured `X-LivePulse-Token` / `Authorization: Bearer <token>` header (HTTP/WS) or broker credentials (MQTT) with `401 Unauthorized`.
2. **Firmware-Side Angle & Pulse Clamping:** Independently clamp every channel's target angle to physical safe microsecond limits (`min_us..max_us`) regardless of JSON input.
3. **Stale Command Rejection:** If `expires_at` is in the past (requires NTP/clock sync) OR if your firmware tracks command age, reject expired moves with `status: "rejected"`.
4. **Hardware Watchdog Timer (WDT):** If no `/api/v1/heartbeat` arrives for `N` seconds (e.g., 10–15 seconds), automatically detach servo PWM outputs or move channels to safe neutral.
5. **Non-Blocking Motion Interpolation:** Never `delay()` inside the HTTP/WebSocket request loop for 2 seconds; update servo ramps in a periodic timer/FreeRTOS task so one servo never stalls heartbeats or other channels.
6. **Optional `command_id` Deduplication (Required to Enable Retries):** Keep a ring buffer of the last 64–256 processed `command_id` strings; if a duplicate arrives, return `status: "duplicate"` without re-actuating, and advertise `"supports_idempotency": true` in heartbeat.
7. **Honest Feedback Reporting:** Set `"simulated": false` and `"physically_verified": false` unless actual closed-loop angle sensors verify shaft position.

---

## 4. Minimal Reference Integration Examples (**UNVERIFIED**)

> **WARNING — UNVERIFIED TEMPLATE CODE:** The examples below illustrate the JSON wire contract from [`docs/network-protocol-spec.md`](network-protocol-spec.md). They have **not** been compiled or tested against physical ESP32/Arduino hardware and require proper PSU wiring, mechanical clamping, watchdog setup, and bench testing before use.

### Example A: ESP32 Arduino HTTP + PCA9685 Skeleton (UNVERIFIED)

```cpp
// UNVERIFIED REFERENCE TEMPLATE — DO NOT RUN ON LIVE HARDWARE WITHOUT BENCH TESTING
// Dependencies: WiFi.h, WebServer.h, ArduinoJson (v7), Adafruit_PWMServoDriver.h, esp_task_wdt.h

#include <WiFi.h>
#include <WebServer.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>

const char* WIFI_SSID   = "YOUR_LAN_WIFI";
const char* WIFI_PASS   = "YOUR_WIFI_PASS";
const char* AUTH_TOKEN  = "CHANGE-ME-PRIVATE-TOKEN";

WebServer server(9001);
Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver(0x40);

bool emergencyStopped = false;
float lastAngle[8] = {90, 90, 90, 90, 90, 90, 90, 90};
const float SAFE_MIN = 15.0f;
const float SAFE_MAX = 165.0f;

uint16_t angleToTicks(float deg) {
  float clamped = constrain(deg, SAFE_MIN, SAFE_MAX);
  // Typical 50Hz PCA9685 ticks (approx 102..512 for 500..2500us) — calibrate for your servos!
  return (uint16_t)map((long)(clamped * 10), 0, 1800, 120, 490);
}

bool checkAuth() {
  if (server.header("X-LivePulse-Token") == AUTH_TOKEN) return true;
  server.send(401, "application/json", "{\"detail\":\"Unauthorized\"}");
  return false;
}

void handleHeartbeat() {
  if (!checkAuth()) return;
  JsonDocument doc;
  doc["device_id"] = "esp32-pca9685-01";
  doc["firmware_version"] = "0.1.0-ref";
  doc["simulated"] = false;
  doc["emergency_stopped"] = emergencyStopped;
  doc["uptime_seconds"] = millis() / 1000.0;
  JsonObject caps = doc["capabilities"].to<JsonObject>();
  caps["supports_ack"] = true;
  caps["supports_heartbeat"] = true;
  caps["supports_idempotency"] = false; // Keep false unless command_id ring-buffer dedup is added!
  caps["supports_emergency_stop"] = true;
  caps["supports_physical_feedback"] = false;
  caps["channels"] = 8;
  String out;
  serializeJson(doc, out);
  server.send(200, "application/json", out);
}

void handleCommand() {
  if (!checkAuth()) return;
  if (emergencyStopped) {
    server.send(409, "application/json", "{\"status\":\"rejected\",\"message\":\"Device E-STOP active\"}");
    return;
  }
  JsonDocument req;
  if (deserializeJson(req, server.arg("plain"))) {
    server.send(400, "application/json", "{\"status\":\"rejected\",\"message\":\"Invalid JSON\"}");
    return;
  }
  int ch = req["channel"] | 0;
  float angle = req["target_angle"] | 90.0f;
  const char* cid = req["command_id"] | "";
  if (ch < 1 || ch > 8 || angle < SAFE_MIN || angle > SAFE_MAX) {
    server.send(422, "application/json", "{\"status\":\"rejected\",\"message\":\"Channel or angle out of safe bounds\"}");
    return;
  }

  // Write PWM pulse to PCA9685 channel (0-indexed)
  pwm.setPWM(ch - 1, 0, angleToTicks(angle));
  lastAngle[ch - 1] = angle;

  JsonDocument resp;
  resp["command_id"] = cid;
  resp["channel"] = ch;
  resp["status"] = "accepted"; // Open-loop PWM write accepted
  resp["acknowledged_angle"] = angle;
  resp["physically_verified"] = false;
  resp["simulated"] = false;
  String out;
  serializeJson(resp, out);
  server.send(200, "application/json", out);
}

void handleEstop() {
  if (!checkAuth()) return;
  emergencyStopped = true;
  for (int i = 0; i < 8; i++) {
    pwm.setPWM(i, 0, 0); // Release PWM pulses immediately
  }
  server.send(200, "application/json", "{\"emergency_stopped\":true}");
}

void setup() {
  Wire.begin();
  pwm.begin();
  pwm.setPWMFreq(50);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) delay(250);

  const char* headerKeys[] = {"X-LivePulse-Token", "Authorization"};
  server.collectHeaders(headerKeys, 2);
  server.on("/api/v1/heartbeat", HTTP_GET, handleHeartbeat);
  server.on("/api/v1/command", HTTP_POST, handleCommand);
  server.on("/api/v1/estop", HTTP_POST, handleEstop);
  server.begin();
}

void loop() {
  server.handleClient();
  // Production firmware MUST also implement a heartbeat watchdog timer here.
}
```

### Example B: Transport Selection Guidance

| Choose... | When your hardware has... |
|---|---|
| **WebSocket (`/ws/device`)** | ESP32 or Raspberry Pi needing lowest local RTT (`~2 ms` localhost p50) and full-duplex command/ack streaming. |
| **HTTP (`/api/v1/command`)** | Simplest microcontroller firmware (`WebServer` / `ESPAsyncWebServer`) where `~15–20 ms` LAN RTT is plenty for mechanical servos. |
| **MQTT (`livepulse/device/#`)** | Multiple LAN devices or an existing Eclipse Mosquitto broker where decoupled pub/sub telemetry is preferred. |
