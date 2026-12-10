"""HTTP local network transport with connection pooling, auth, heartbeat, and idempotency-gated retries."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

import httpx

from backend.models.config import TransportConfig
from backend.models.servo import CommandAck, ServoCommand
from backend.transports.base import (
    DeviceCapabilities,
    DeviceStatus,
    DeviceTransport,
    TransportError,
)

logger = logging.getLogger("livepulse.transport.http")


class HttpDeviceTransport(DeviceTransport):
    protocol_name = "http"

    def __init__(self, config: TransportConfig) -> None:
        super().__init__(config)
        self._client: Optional[httpx.AsyncClient] = None

    @property
    def base_url(self) -> str:
        return f"http://{self.config.host}:{self.config.port}"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.config.auth_token:
            headers["Authorization"] = f"Bearer {self.config.auth_token}"
            headers["X-LivePulse-Token"] = self.config.auth_token
        return headers

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            timeout = httpx.Timeout(self.config.timeout_ms / 1000.0)
            limits = httpx.Limits(max_connections=16, max_keepalive_connections=8)
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers=self._headers(),
                timeout=timeout,
                limits=limits,
            )
        return self._client

    async def connect(self) -> DeviceStatus:
        self._ensure_client()
        return await self.heartbeat()

    async def disconnect(self) -> None:
        self._connected = False
        self._last_status.connected = False
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def heartbeat(self) -> DeviceStatus:
        client = self._ensure_client()
        t0 = time.perf_counter()
        try:
            resp = await client.get("/api/v1/heartbeat")
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            if resp.status_code == 401 or resp.status_code == 403:
                self._connected = False
                self._last_status = DeviceStatus(
                    connected=False,
                    protocol=self.protocol_name,
                    error=f"Authentication rejected by device (HTTP {resp.status_code})",
                )
                return self._last_status
            resp.raise_for_status()
            data = resp.json()
            caps_raw = data.get("capabilities", {})
            caps = DeviceCapabilities(
                supports_ack=bool(caps_raw.get("supports_ack", True)),
                supports_heartbeat=bool(caps_raw.get("supports_heartbeat", True)),
                supports_idempotency=bool(caps_raw.get("supports_idempotency", False)),
                supports_emergency_stop=bool(caps_raw.get("supports_emergency_stop", False)),
                supports_physical_feedback=bool(caps_raw.get("supports_physical_feedback", False)),
                channels=int(caps_raw.get("channels", 8)),
                firmware_version=str(data.get("firmware_version", "unknown")),
                simulated=bool(data.get("simulated", False)),
            )
            self._capabilities = caps
            self._connected = True
            self._last_status = DeviceStatus(
                connected=True,
                simulated=caps.simulated,
                device_id=str(data.get("device_id", "http-device")),
                protocol=self.protocol_name,
                firmware_version=caps.firmware_version,
                emergency_stopped=bool(data.get("emergency_stopped", False)),
                uptime_seconds=float(data.get("uptime_seconds", 0.0)),
                last_heartbeat_at=time.time(),
                heartbeat_latency_ms=latency_ms,
                capabilities=caps,
                error=None,
            )
            return self._last_status
        except Exception as exc:
            self._connected = False
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=str(exc),
            )
            return self._last_status

    async def send_command(self, command: ServoCommand) -> CommandAck:
        client = self._ensure_client()
        payload = command.to_wire_payload()
        attempt = 0

        while True:
            t0 = time.perf_counter()
            try:
                resp = await client.post("/api/v1/command", json=payload)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                if resp.status_code in (401, 403):
                    self._connected = False
                    raise TransportError(
                        f"Device authentication failed (HTTP {resp.status_code})",
                        retryable=False,
                        code="auth_error",
                    )
                if resp.status_code >= 500:
                    raise TransportError(
                        f"Device HTTP {resp.status_code}: {resp.text[:200]}",
                        retryable=True,
                        code=f"http_{resp.status_code}",
                    )
                data = resp.json()
                self._connected = True
                ack = CommandAck(
                    command_id=str(data.get("command_id", command.command_id)),
                    channel=int(data.get("channel", command.channel)),
                    status=data.get("status", "accepted" if resp.is_success else "rejected"),
                    acknowledged_angle=data.get("acknowledged_angle"),
                    physically_verified=bool(data.get("physically_verified", False)),
                    simulated=bool(data.get("simulated", self._capabilities.simulated)),
                    device_timestamp=float(data.get("device_timestamp", time.time())),
                    latency_ms=elapsed_ms,
                    message=str(data.get("message", "")),
                    error_code=data.get("error_code"),
                )
                return ack
            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError, TransportError) as exc:
                retryable = getattr(exc, "retryable", True)
                if retryable and self.can_safely_retry(attempt, command):
                    attempt += 1
                    backoff_s = (self.config.retry_backoff_ms / 1000.0) * attempt
                    logger.warning(
                        "HTTP command %s failed (%s); idempotent retry %d/%d in %.2fs",
                        command.command_id,
                        exc,
                        attempt,
                        self.config.max_retries,
                        backoff_s,
                    )
                    await asyncio.sleep(backoff_s)
                    continue
                if isinstance(exc, (httpx.ConnectError, httpx.NetworkError)):
                    self._connected = False
                raise TransportError(str(exc), retryable=False, code="http_dispatch_failed") from exc

    async def send_emergency_stop(self, reason: str = "Emergency stop") -> bool:
        client = self._ensure_client()
        try:
            resp = await client.post("/api/v1/estop", json={"reason": reason, "timestamp": time.time()})
            return resp.is_success
        except Exception as exc:
            logger.warning("Failed sending HTTP E-STOP to device: %s", exc)
            return False
