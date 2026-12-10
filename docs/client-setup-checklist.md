# LivePulse — First-Time Operator Setup Checklist

This step-by-step checklist walks a non-technical operator from fresh download to a safe, verified 8-servo live session—without editing source code.

---

## Step 1: Install Dependencies

1. Ensure **Python 3.11+** and **Node.js 18+** are installed on your Windows PC.
2. Open PowerShell in the `LivePulse` folder and run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
   ```
3. Confirm the script completes without red errors and creates `.venv/` and `frontend/dist/`.

---

## Step 2: Launch LivePulse

1. Double-click **`scripts\start-all.bat`** (or run `powershell -ExecutionPolicy Bypass -File .\scripts\start-all.ps1`).
   - *Port Conflict Note:* If another program is already using port `8000` or `9001`, LivePulse will display an actionable message telling you which process holds the port. You can launch on an alternate port with:
     ```powershell
     .\scripts\start-backend.ps1 -Port 8088
     ```
2. Open your browser to **`http://127.0.0.1:8000`** (or the custom port you chose).
3. Verify the top status bar loads with the red **EMERGENCY STOP** button clearly visible.

---

## Step 3: Configure Your TikTok Username

1. Open **Settings** (or use the quick handle box on **Overview**).
2. Under **TikTok LIVE Source**, enter your creator handle **without `@`** (for example `mycreatorname`, 2–24 letters/numbers/dots/underscores).
3. *(Optional)* If you have an **EulerStream API Key** for higher TikTokLive signing reliability, paste it into **EulerStream API Key**.
4. Click **Save & Apply Configuration**. (LivePulse hot-reloads without restarting.)

---

## Step 4: Configure the Microcontroller Address & Protocol

1. For initial software testing **without physical hardware**, keep:
   - **Protocol:** `HTTP` (or `WebSocket`)
   - **Host:** `127.0.0.1`
   - **Port:** `9001`
2. When switching to your **physical LAN microcontroller** (ESP32, Raspberry Pi, etc.):
   - Set **Protocol** to the transport implemented by your firmware (`WebSocket` recommended for lowest latency; `HTTP` simplest; `MQTT` if using a local LAN broker).
   - Set **Host** to your microcontroller's static LAN IP address (e.g., `192.168.1.50` — enter only the IP/hostname, **never** include `http://` or `/path`).
   - Change **Auth Token** from `livepulse-local-dev-token` to a strong private token matching your microcontroller firmware.
   - Leave **Device Supports Idempotency** **OFF** unless your firmware explicitly deduplicates incoming `command_id` values.
3. Click **Save & Apply Configuration**.

---

## Step 5: Verify Connectivity with Connection Diagnostics

1. Go to the **Overview** tab.
2. Click **Run Diagnostics** inside the **Connection & Readiness Diagnostics** panel.
3. Review all 6 checks:
   - **Microcontroller:** Confirm `Connected` and check whether it shows `Virtual Microcontroller` (simulated) or `Hardware Microcontroller`.
   - **Command Retry Policy:** Confirm `OK` (aligned with device capabilities).
   - **Position Verification Mode:** Note whether your device is open-loop/simulated or provides physical sensor feedback.
   - **TikTokLive Connector:** Confirm `TikTokLive v7.0.1` is compatible and your username passed validation.
   - **Configuration Hygiene:** Before a real show, ensure `[EXAMPLE]` rules are replaced and the default dev `auth_token` is changed.
   - **Storage & Command Accounting:** Confirm `DB errors = 0` and `unaccounted = 0`.

---

## Step 6: Safely Test All Eight Servo Channels

> **Hardware Safety Warning:** Before testing physical servos for the first time, remove mechanical arms/linkages (or verify clear travel range), keep one hand on your **physical power cutoff switch**, and keep default conservative limits (`15°–165°`, `max_simultaneous_moving_servos = 2`).

1. Open the **8-Servo Control** tab.
2. Test **Channel 1** first using a small movement (e.g., `90°` → `105°`, duration `500 ms`) and click **Send Test Move**.
3. Verify the channel badge updates to `SIMULATED ACK` (Virtual MCU) or `CONTROLLER ACK` (physical open-loop MCU) and inspect actual physical motion.
4. Repeat one channel at a time for **Channels 2 through 8**.
5. **Drill the Emergency Stop:**
   - Click the red **EMERGENCY STOP** button in the top bar.
   - Confirm manual test commands are rejected (`422`) while E-STOP is active.
   - Click **Reset & Home** only when all linkages are physically clear.
6. Only after verifying mechanical clearance and external PSU capacity, tune per-channel `min_angle`, `max_angle`, `safe_angle`, and `max_simultaneous_moving_servos` in **Settings**.

---

## Step 7: Configure Gift & Interaction Mappings + Save a Backup

1. Open the **Event Mapping** tab.
2. Review the built-in `[EXAMPLE]` rules. Disable or delete any example rules you do not want active during your broadcast.
3. Click **New Rule** to map your own gifts (by Gift Name or Gift ID), gift streaks (`on_complete`, `on_increment`, or `on_threshold`), likes, comments (with optional keyword filter), follows, or shares to one or multiple servo channels.
4. Use **Validate** and **Dry-Run Test** on each rule before enabling it.
5. Open **Settings → Configuration Backups & Restore**, enter a label (e.g., `Verified Show Config v1`), and click **Create Backup**.
   - If a future edit breaks a mapping, click **Restore** next to any saved backup to roll back cleanly without restarting.
   - You can also use **Export JSON** in Event Mapping to save an offline copy on a USB drive.

---

## Step 8: Start Monitoring a Live TikTok Broadcast

1. Confirm your TikTok stream is **LIVE** and public.
2. On **Overview**, click **Connect LIVE**.
3. Confirm the top bar switches from `SIMULATION` to **`LIVE`** and TikTok status shows `CONNECTED`.
   - Note: While `LIVE` mode is active, Simulation Lab buttons are intentionally locked (`409 Conflict`) so test events can never mix into a live broadcast.
4. Monitor **Overview → Command Lifecycle Reconciliation** and the **Event Monitor** tab to confirm every viewer interaction resolves cleanly (`completed`, `rejected`, `dropped`, `coalesced`, etc.) with `unaccounted = 0`.
5. After your broadcast finishes, click **Disconnect LIVE**, verify servos returned to their safe neutral position, and power down the servo PSU.

---

## Quick Pre-Show Checklist (60 Seconds)

- [ ] Servo external PSU connected with physical E-STOP switch within arm's reach
- [ ] **Run Diagnostics** shows microcontroller connected, `unaccounted = 0`, `DB errors = 0`
- [ ] Default `livepulse-local-dev-token` changed (for LAN hardware)
- [ ] Unwanted `[EXAMPLE]` rules disabled or deleted
- [ ] Named Configuration Backup saved in **Settings**
- [ ] Software **EMERGENCY STOP** and **Reset & Home** tested once before going LIVE
