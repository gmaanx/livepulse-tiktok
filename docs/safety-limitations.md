# LivePulse Hardware Safety & Engineering Limitations

Physical actuators driven by live internet audiences create mechanical, electrical, and thermal hazards. LivePulse implements defense-in-depth software guards, but **software alone cannot guarantee physical safety**.

## 1. Software Safety Guards Implemented in LivePulse

1. **Conservative Default Angle Bounds (`15°–165°`):** Prevents accidental end-stop binding on standard 180° hobby servos until the client confirms exact mechanical linkages.
2. **Movement Duration Bounds (`150 ms – 5000 ms`):** Prevents zero-duration instantaneous torque spikes or hung movements.
3. **Per-Servo Cooldown & Frequency Caps:** Limits command rate per servo (`4 cmd/s` default) and globally (`20 cmd/s` default) to prevent chatter and overheating.
4. **Simultaneous Movement & Power Budget Limiter:** Defaults to `max_simultaneous_moving_servos = 2` and `max_power_budget_ma = 1200 mA` so eight servos do not stall simultaneously and brown out a power supply.
5. **Bounded Per-Channel Queues & Stale Command Expiration (`command_ttl_ms = 3000 ms`):** Prevents unbounded RAM growth and guarantees delayed commands are dropped rather than firing unexpectedly minutes later.
6. **Emergency Stop & Manual Reset:** Immediately blocks all new commands, cancels pending queues across all 8 channels, interrupts active hold timers, and signals `/estop` to the microcontroller.
7. **No Stale Replay on Reconnect or Restart:** Commands created before a device reconnection are rejected; any leftover `queued` or `dispatched` SQLite rows from a prior process are marked `expired` on startup.
8. **No Blind Movement Retries:** Automatic retries on timeout are strictly disabled unless both configuration AND device capabilities confirm `command_id` idempotency.
9. **Honest Position Verification:** The system explicitly separates `REQUESTED_ONLY`, `SIMULATED_ACKNOWLEDGED`, `CONTROLLER_ACKNOWLEDGED` (open-loop), and `PHYSICALLY_VERIFIED` (sensor-backed).

## 2. Mandatory Hardware & Firmware Protections (Out of Software Scope)

Before deploying with physical servos, the client's hardware and firmware **MUST** include:

- **Physical Emergency Stop Switch:** A hardwired power cutoff switch breaking the servo V+ supply rail independently of Wi-Fi, LAN, or host PC state.
- **Microcontroller Firmware Watchdog Timer (WDT):** Automatic PWM detach or neutral safe positioning if host heartbeats stop arriving.
- **Hardware / Firmware PWM Clamping:** Firmware-enforced microsecond pulse limits (`min_us..max_us`) independent of incoming JSON values.
- **Adequately Rated External Servo Power Supply:** Isolated 5V–6V PSU sized for peak simultaneous stall current + over-current fuse/breaker + thermal protection.
- **Mechanical Safety Enclosures & Pinch Guards:** Physical barriers protecting operators and bystanders from moving linkages.

## 3. Known Unresolved Dependencies & Pending Validations

1. **Physical Microcontroller & Servo Hardware Acceptance:** Pending delivery/connection of the client's actual microcontroller, firmware, PSU, and 8-servo assembly. All current device integration tests ran against the standalone Virtual Microcontroller over real localhost TCP sockets.
2. **Authorized Live TikTok Stream Validation:** Pending live end-to-end validation against an authorized active TikTok LIVE creator broadcast.
3. **Unofficial TikTok Connector Risk:** `TikTokLive` v7.0.1 is an unofficial community library (Modified AGPL-3.0) relying on EulerStream signing; upstream TikTok protocol changes can require connector updates.
