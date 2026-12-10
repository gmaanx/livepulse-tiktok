"""HTTP local network transport with connection pooling, strict response validation, and safe retries."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

import httpx

from backend.errors import format_transport_error
from backend.models.config import TransportConfig
from backend.models.servo import CommandAck, ServoCommand
from backend.transports.base import (
    DeviceStatus,
    DeviceTransport,
    TransportError,
    parse_command_ack,
    parse_heartbeat_status,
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
            if resp.status_code in (401, 403):
                self._connected = False
                self._last_status = DeviceStatus(
                    connected=False,
                    protocol=self.protocol_name,
                    capabilities=self._capabilities,
                    error=(
                        f"Device authentication rejected (HTTP {resp.status_code}). "
                        "Verify auth_token in Settings matches the microcontroller or Virtual MCU."
                    ),
                )
                return self._last_status
            resp.raise_for_status()
            try:
                data = resp.json()
            except ValueError as exc:
                raise TransportError(
                    f"Microcontroller heartbeat returned non-JSON body: {resp.text[:120]!r}",
                    retryable=False,
                    code="invalid_device_response",
                ) from exc

            caps, status = parse_heartbeat_status(
                data,
                protocol=self.protocol_name,
                latency_ms=latency_ms,
                default_device_id="http-device",
            )
            self._capabilities = caps
            self._connected = True
            self._last_status = status
            return self._last_status
        except Exception as exc:
            self._connected = False
            msg, _ = format_transport_error(
                exc,
                protocol=self.protocol_name,
                host=self.config.host,
                port=self.config.port,
                timeout_ms=self.config.timeout_ms,
            )
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=msg,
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
                        f"Device authentication failed (HTTP {resp.status_code}). Check auth_token in Settings.",
                        retryable=False,
                        code="auth_error",
                        outcome_unknown=False,
                        disconnected=True,
                    )
                if resp.status_code == 503:
                    self._connected = False
                    raise TransportError(
                        f"Microcontroller reported unavailable (HTTP 503): {resp.text[:160]}",
                        retryable=True,
                        code="device_unavailable",
                        outcome_unknown=False,
                        disconnected=True,
                    )
                if resp.status_code >= 500:
                    raise TransportError(
                        f"Device HTTP {resp.status_code}: {resp.text[:200]}",
                        retryable=True,
                        code=f"http_{resp.status_code}",
                        outcome_unknown=True,
                    )
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise TransportError(
                        f"Microcontroller returned malformed non-JSON response (HTTP {resp.status_code}): {resp.text[:120]!r}",
                        retryable=False,
                        code="invalid_device_response",
                        outcome_unknown=True,
                    ) from exc

                ack = parse_command_ack(
                    data,
                    command=command,
                    capabilities=self._capabilities,
                    elapsed_ms=elapsed_ms,
                    http_success=resp.is_success,
                )
                self._connected = True
                return ack
            except (
                httpx.TimeoutException,
                httpx.ConnectError,
                httpx.NetworkError,
                httpx.ProtocolError,
                TransportError,
            ) as exc:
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

                is_disconnected = bool(
                    getattr(exc, "disconnected", False)
                    or isinstance(exc, (httpx.ConnectError, httpx.NetworkError, httpx.ProtocolError))
                )
                if is_disconnected:
                    self._connected = False
                    self._last_status.connected = False

                msg, outcome_unknown = format_transport_error(
                    exc,
                    protocol=self.protocol_name,
                    host=self.config.host,
                    port=self.config.port,
                    timeout_ms=self.config.timeout_ms,
                )
                if isinstance(exc, TransportError):
                    outcome_unknown = exc.outcome_unknown
                raise TransportError(
                    msg,
                    retryable=False,
                    code=getattr(exc, "code", "http_dispatch_failed"),
                    outcome_unknown=outcome_unknown,
                    disconnected=is_disconnected,
                ) from exc

    async def send_emergency_stop(self, reason: str = "Emergency stop") -> bool:
        client = self._ensure_client()
        try:
            resp = await client.post("/api/v1/estop", json={"reason": reason, "timestamp": time.time()})
            return resp.is_success
        except Exception as exc:
            logger.warning("Failed sending HTTP E-STOP to device: %s", exc)
            return False
