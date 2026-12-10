# TikTok LIVE Connection Guide & Connector Feasibility Assessment

## 1. Connector Evaluation & Unofficial API Disclosure

LivePulse integrates **`TikTokLive` v7.0.1** (Python `asyncio` client) behind the pluggable `EventSourceConnector` interface (`backend/connectors/base.py`), allowing the upstream provider to be replaced without modifying the core pipeline.

### Feasibility & Status Assessment (Evaluated Against Installed `TikTokLive==7.0.1`)

| Criterion | Assessment |
|---|---|
| **Compatibility** | Verified installable and import-clean on Python 3.12 (`TikTokLive 7.0.1`, `TikTokLiveProto 0.2.2`, `EulerApiSdk 0.1.0`). Exposes `TikTokLiveClient`, `GiftEvent`, `LikeEvent`, `CommentEvent`, `FollowEvent`, `ShareEvent`, `ConnectEvent`, `DisconnectEvent`, and `LiveEndEvent`. |
| **Maintenance Status** | Actively maintained open-source community project (v7.x branch aligned with modern Python 3.10–3.13 and `betterproto2`). |
| **License Disclosure** | **`TikTokLive` is licensed under Modified AGPL-3.0.** Commercial redistribution or SaaS hosting requires legal review of Modified AGPL-3.0 obligations or replacing the adapter with a commercially licensed connector. |
| **Unofficial API Dependency** | **TikTok does NOT provide a public, general-access official WebSocket API for LIVE room gifts/chat.** `TikTokLive` reverse-engineers TikTok's WebCast protobuf protocol and relies on **EulerStream** (`EulerApiSdk`) for WebSocket signature generation. |
| **Known Limitations** | 1. Upstream TikTok protocol changes can break connectivity until `TikTokLive` / EulerStream patches are released.<br>2. Anonymous signing is subject to EulerStream rate limits (`SignatureRateLimitError`); heavy or multi-stream usage typically requires an EulerStream API key (`LIVEPULSE_TIKTOK_SIGN_API_KEY`).<br>3. TikTok batches `LikeEvent` updates rather than emitting every tap individually.<br>4. Age-restricted, private, or region/captcha-blocked rooms cannot be accessed anonymously. |
| **Permitted Usage & Compliance** | LivePulse operates strictly read-only on public streams, **never bypasses captchas, age restrictions, or blocks**, and requires the client to confirm compliance with TikTok's Terms of Service and creator authorization before production use. |

## 2. How to Connect to an Active TikTok LIVE Stream

1. Ensure the target creator is currently broadcasting a **public** TikTok LIVE stream.
2. Open the LivePulse dashboard (`http://127.0.0.1:8000`) -> **Overview** tab.
3. Enter the creator's username (without `@`, e.g. `creator_handle`) and click **Connect LIVE**.
4. *(Optional)* If you encounter signing rate limits, enter your EulerStream API key under **Settings -> TikTok LIVE Source** and click **Save & Apply Changes**.

## 3. Supported Events & Error Handling

| Event / Condition | LivePulse Behavior |
|---|---|
| `GiftEvent` (including cumulative streaks) | Normalized with gift ID, normalized name, cumulative `repeat_count`, `repeat_end`, `streakable`, and `group_id`; processed through `GiftStreakProcessor`. |
| `LikeEvent`, `CommentEvent`, `FollowEvent`, `ShareEvent` | Normalized with user metadata, like batch count, or comment text; evaluated by indexed `RuleEngine`. |
| `ConnectEvent`, `DisconnectEvent`, `LiveEndEvent` | Updates live connection telemetry; `DisconnectEvent` / `LiveEndEvent` triggers safe streak interruption handling. |
| Invalid Username / `UserNotFoundError` | Rejected immediately (`invalid_username` / `user_not_found`); does not spin in retry loops. |
| Offline Stream (`UserOfflineError`) | Marked `OFFLINE`; retries automatically with exponential backoff + jitter (`2s -> 60s`). |
| Rate Limit (`SignatureRateLimitError`) | Marked `RATE_LIMITED`; enforces minimum 15-second cooldown before backoff retry. |
| Age Restricted / Blocked (`AgeRestrictedError`, `WebcastBlockedError`) | Respected as terminal `platform_access_restricted` error; no bypass attempted. |
| Connector Version Mismatch | Startup compatibility check detects missing v7.x APIs and surfaces `connector_incompatible`. |

## 4. Strict Live vs. Simulation Isolation

- When a real TikTok connection fails, drops, or goes offline, LivePulse **NEVER silently switches to simulated data**.
- While LIVE mode is active, the **Simulation Laboratory** endpoints return HTTP `409 Conflict` until the operator explicitly disconnects the LIVE stream.
- **Pending Real-Stream Validation:** Live production validation against an authorized client TikTok LIVE account remains explicitly marked as **pending** until conducted with the client's stream.
