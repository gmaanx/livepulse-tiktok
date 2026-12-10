# LivePulse — Known Limitations & Unresolved Dependencies

LivePulse is engineered for transparent, predictable physical automation. Operators and stakeholders must understand the exact technical, safety, and legal boundaries below before deploying in production.

---

## 1. Software Safety Controls vs. Physical Hardware Guarantees

LivePulse enforces defense-in-depth **software** guards (angle clamping, duration bounds, cooldowns, global/per-servo rate limits, simultaneous movement and power-budget gating, stale TTL expiration, no blind retries, and software E-STOP). However, **software cannot substitute for physical electrical and mechanical protection**:

- **Network Partition During Movement:** If Wi-Fi drops or the PC freezes mid-movement, LivePulse cannot send an `/estop` packet. A **firmware watchdog timer (WDT)** on the microcontroller and a **hardwired servo V+ Emergency Stop switch** remain mandatory.
- **Mechanical Obstruction / Overheating:** Standard hobby RC servos do not report torque stall, temperature, or blocked linkages back to the host. An appropriately sized external PSU with over-current fuse/breaker and physical pinch guards are required.
- **Open-Loop Position Reporting:** Unless the client's hardware includes closed-loop angle sensors (potentiometer ADC readback, magnetic encoders, or smart serial bus servos) AND advertises `supports_physical_feedback: true`, LivePulse strictly reports acknowledgements as **`CONTROLLER ACK (open-loop)`** or **`SIMULATED ACK`**—never **`PHYSICALLY VERIFIED`**.

See [`docs/safety-limitations.md`](safety-limitations.md) for the complete safety checklist.

---

## 2. Unofficial TikTok LIVE Connector Dependency & License

- **No Official TikTok LIVE Event API:** TikTok does not provide a public general-purpose API for LIVE gifts, streaks, likes, and comments. LivePulse integrates the community-maintained **`TikTokLive` v7.0.1** Python library.
- **External Signing Service (EulerStream):** `TikTokLive` depends on `EulerApiSdk` (`v0.1.0`) to sign WebSocket handshakes. Anonymous EulerStream tiers are rate-limited (`rate_limited` errors); high-uptime commercial streams may require an operator-provided EulerStream API key configured in **Settings**.
- **Upstream Protocol Breakage Risk:** TikTok periodically changes its internal WebCast protobuf schema or anti-abuse checks. LivePulse never bypasses platform restrictions (`platform_access_restricted`, `age_restricted`) and isolates the connector behind `backend/connectors/base.py` so it can be swapped cleanly if upstream APIs change.
- **License Obligation (Modified AGPL-3.0):** `TikTokLive` is licensed under **Modified AGPL-3.0**. Before redistributing LivePulse commercially or hosting it as a multi-tenant network service, consult legal counsel regarding AGPL-3.0 source-disclosure obligations (or replace the connector adapter). See [`docs/third-party-licenses.md`](third-party-licenses.md).

---

## 3. Pending External Validations (Explicitly Not Yet Complete)

| Validation Item | Current State | What Is Required to Close |
|---|---|---|
| **Physical 8-Servo Microcontroller Acceptance** | **Pending** | Connect client's actual microcontroller + firmware + external servo PSU + 8 servos; run [`docs/client-setup-checklist.md`](client-setup-checklist.md) Steps 4–6 and confirm physical travel, thermal behavior, and hardware E-STOP cutoff. |
| **Authorized Live TikTok LIVE Broadcast Test** | **Validated (Passive Live — Phase 10)** | Validated passively for `470.02 s` (`7m 50s`) against public stream `@caothulienquan.official` (Room `7717543037160737537`): `226` real LIVE events (`134` likes, `73` comments incl. `6` handshake duplicates caught, `15` real gift packets across `7` streaks incl. a real 2-Rose cumulative streak, `2` follows, `1` share, `1` connect), `72/72` reconciled Virtual MCU commands (`0` errors, `0` unaccounted). See [`docs/phase10-live-validation-report.md`](phase10-live-validation-report.md). Note: `on_complete`/`on_threshold`/multi-servo gift rules and `live_end` did not occur organically during this session and remain validated synthetically; re-verify on the client's creator account before go-live. |
| **Full 1h / 8h / 12h Endurance Soak Runs** | **Harness Ready — Full Soaks Pending** | A 30.25-second smoke soak passed (`benchmarks/results/soak_smoke.json`) and a 7m 50s live passive run confirmed flat RSS (`-6.26 MB`). Operators should run `--preset 1h`, `--preset 8h`, and/or `--preset 12h` on the target deployment PC before unattended multi-hour shows. |

---

## 4. Architectural & Operational Boundaries

- **Single-Host Local LAN Scope:** LivePulse is intentionally designed as a lightweight single-host local controller (`127.0.0.1` UI/API default) communicating with a local LAN microcontroller. Do **not** expose the FastAPI control API or microcontroller endpoints directly to the public internet without a hardened reverse proxy, TLS, and strong authentication.
- **Plaintext Local Transport:** Built-in HTTP, WebSocket, and MQTT adapters use LAN cleartext + shared auth token by default to keep microcontroller integration lightweight (especially on ESP32/ESP8266). Use an isolated LAN/VLAN or terminate TLS at a local proxy/Mosquitto broker if your network is untrusted.
- **Clock Skew & Stale Expiration:** Command `expires_at` is an epoch timestamp sent to the microcontroller. LivePulse enforces `expires_at` locally before dispatch regardless of device clock sync, but device-side TTL checking requires the microcontroller to sync NTP (or check relative command age).
- **Simulated vs. Real Latencies:** All benchmark figures in [`docs/benchmark-report.md`](benchmark-report.md) measure software processing and localhost loopback network round-trips only—not TikTok internet CDN propagation delay (typically 300–2,000 ms) or physical RC servo travel time (typically 150–600 ms for 60°–120°).
