# Third-Party Dependencies, Licenses & Unofficial API Disclosure

## Unofficial API Dependency Disclosure

LivePulse uses the open-source **`TikTokLive`** Python library (`v7.0.1`) to receive live room events from public TikTok LIVE broadcasts.
- **Not an Official TikTok API:** TikTok does not currently offer a general-purpose public WebSocket API for LIVE gifts and viewer interactions. `TikTokLive` implements reverse-engineered WebCast protocol clients and depends on **EulerStream** (`EulerApiSdk`) for WebSocket signature generation.
- **License Caution (Modified AGPL-3.0):** `TikTokLive` is distributed under **Modified AGPL-3.0**. Review license obligations before commercial redistribution or hosted SaaS deployment. Because LivePulse isolates TikTok connectivity behind the `EventSourceConnector` interface (`backend/connectors/base.py`), the connector can be replaced with any future official or commercially licensed event feed without rewriting core application logic.

## Backend & Simulator Python Dependencies

| Package | Tested Version | License | Purpose |
|---|---|---|---|
| `TikTokLive` | 7.0.1 | Modified AGPL-3.0 | Unofficial TikTok LIVE event connector |
| `EulerApiSdk` | 0.1.0 | MIT (see PyPI) | Signing client dependency of `TikTokLive` |
| `fastapi` | 0.166.0 | MIT | Async REST & WebSocket backend framework |
| `uvicorn` | 0.56.0 | BSD-3-Clause | ASGI server |
| `pydantic` | 2.14.4 | MIT | Strict data & configuration validation |
| `pydantic-settings` | 2.16.4 | MIT | Environment settings support |
| `httpx` | 0.28.1 | BSD-3-Clause | Async HTTP client with connection pooling |
| `websockets` | 17.4 | BSD-3-Clause | Async WebSocket client/server library |
| `paho-mqtt` | 2.2.0 | EPL-2.0 OR BSD-3-Clause | MQTT 3.1.1/5.0 client library |
| `aiosqlite` | 0.22.1 | MIT | Async SQLite driver |
| `psutil` | 7.2.2 | BSD-3-Clause | Process CPU & memory RSS telemetry |
| `PyYAML` | 6.0.4 | MIT | Optional YAML support |
| `python-dotenv` | 1.2.4 | BSD-3-Clause | `.env` loading |
| `pytest` | 9.2.0 | MIT | Automated test runner |
| `pytest-asyncio` | 1.5.0 | Apache-2.0 | Async test support |

## Frontend JavaScript / TypeScript Dependencies

| Package | Version | License | Purpose |
|---|---|---|---|
| `react` / `react-dom` | 18.3.x | MIT | Dashboard UI runtime |
| `lucide-react` | 0.469.x | ISC | Consistent single-stroke engineering icons |
| `vite` / `@vitejs/plugin-react` | 6.x / 4.x | MIT | Fast build & dev bundler |
| `typescript` | 5.6.x | Apache-2.0 | Static type safety |

## Optional Infrastructure (Docker Compose)
- **Eclipse Mosquitto 2** (`eclipse-mosquitto:2`): EPL-2.0 / EDL-1.0 — local LAN MQTT broker for production MQTT deployments.
