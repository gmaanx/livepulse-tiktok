# Client Handover Checklist

Use this checklist when transitioning LivePulse from software demonstration (Virtual Microcontroller + Simulation Lab) to live client hardware and an authorized TikTok LIVE stream.

## Phase A — Software Delivery Verification (Completed)
- [x] Complete modular source code delivered (`backend/`, `frontend/`, `simulator/`, `tests/`, `benchmarks/`, `configs/`, `docs/`, `scripts/`).
- [x] One-step Windows setup (`scripts/setup.ps1`) and launch (`scripts/start-all.bat`) verified.
- [x] Standalone backend runs independently without the dashboard (`scripts/start-backend.ps1`).
- [x] All 33 automated tests pass (`pytest -v`).
- [x] Reproducible 100 / 1,000 / 10,000 event load tests and local benchmarks executed and documented.
- [x] Editable `.drawio` diagrams created for architecture, event workflow, and device communication sequence.

## Phase B — Client Hardware Specifications (Pending Client Input)
- [ ] Confirm target microcontroller model (e.g., ESP32, Pico W, Raspberry Pi) and PWM driver (e.g., PCA9685).
- [ ] Select final local network transport (`HTTP`, `WebSocket`, or `MQTT`) and static LAN IP/port.
- [ ] Configure shared `auth_token` in both firmware and LivePulse Settings (change default `livepulse-local-dev-token`!).
- [ ] Confirm whether firmware implements `command_id` deduplication; keep `device_supports_idempotency = false` unless verified.
- [ ] Verify external servo power supply current rating and set `max_simultaneous_moving_servos` and `max_power_budget_ma` accordingly.
- [ ] Measure mechanical safe travel limits for each of the 8 servos (`min_angle`, `max_angle`, `safe_angle`) and update Settings.
- [ ] Verify hardware E-STOP cutoff switch and firmware watchdog timeout before running automated rules.

## Phase C — Client Event Rules & TikTok LIVE Acceptance (Pending Client Stream)
- [ ] Review and replace all `[EXAMPLE]` rules in `configs/example_config.json` with client-approved gift/interaction mappings.
- [ ] Confirm compliance with TikTok Terms of Service and review `TikTokLive` Modified AGPL-3.0 license disclosure (`docs/third-party-licenses.md`).
- [ ] Configure optional EulerStream signing API key if running long or high-traffic streams.
- [ ] Perform dry-run test against an authorized live TikTok stream with servos physically unloaded/safe first.
- [ ] Verify cumulative gift streaks, emergency stop, and network disconnect recovery with actual hardware.
