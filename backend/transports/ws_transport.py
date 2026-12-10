"""WebSocket local network transport with command_id correlation, heartbeat, and safe retries."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Optional

import websockets

from backend.models.config import TransportConfig
from backend.models.servo import CommandAck, ServoCommand
from backend.transports.base import (
    DeviceCapabilities,
    DeviceStatus,
    DeviceTransport,
    TransportError,
)

logger = logging.getLogger("livepulse.transport.ws")


class WebSocketDeviceTransport(DeviceTransport):
    protocol_name = "websocket"

    def __init__(self, config: TransportConfig) -> None:
        super().__init__(config)
        self._ws: Any = None
        self._reader_task: Optional[asyncio.Task[None]] = None
        self._pending_acks: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_heartbeats: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._send_lock = asyncio.Lock()

    @property
    def ws_url(self) -> str:
        token_q = f"?token={self.config.auth_token}" if self.config.auth_token else ""
        return f"ws://{self.config.host}:{self.config.port}/ws/device{token_q}"

    async def connect(self) -> DeviceStatus:
        await self.disconnect()
        timeout_s = self.config.timeout_ms / 1000.0
        headers = {}
        if self.config.auth_token:
            headers["Authorization"] = f"Bearer {self.config.auth_token}"
            headers["X-LivePulse-Token"] = self.config.auth_token
        try:
            self._ws = await asyncio.wait_for(
                websockets.connect(
                    self.ws_url,
                    additional_headers=headers,
                    open_timeout=timeout_s,
                    ping_interval=None,
                ),
                timeout=timeout_s,
            )
            self._connected = True
            self._reader_task = asyncio.create_task(self._reader_loop(), name="ws-device-reader")
            return await self.heartbeat()
        except Exception as exc:
            self._connected = False
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=str(exc),
            )
            return self._last_status

    async def disconnect(self) -> None:
        self._connected = False
        self._last_status.connected = False
        if self._reader_task:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
            self._reader_task = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        self._fail_all_pending("WebSocket transport disconnected")

    def _fail_all_pending(self, reason: str) -> None:
        for fut in list(self._pending_acks.values()):
            if not fut.done():
                fut.set_exception(TransportError(reason, retryable=True, code="ws_disconnected"))
        self._pending_acks.clear()
        for fut in list(self._pending_heartbeats.values()):
            if not fut.done():
                fut.set_exception(TransportError(reason, retryable=True, code="ws_disconnected"))
        self._pending_heartbeats.clear()

    async def _reader_loop(self) -> None:
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                msg_type = msg.get("type")
                if msg_type == "ack":
                    cid = str(msg.get("command_id", ""))
                    fut = self._pending_acks.pop(cid, None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif msg_type == "heartbeat_ack":
                    hid = str(msg.get("request_id", ""))
                    fut = self._pending_heartbeats.pop(hid, None)
                    if fut and not fut.done():
                        fut.set_result(msg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("WebSocket device reader closed: %s", exc)
        finally:
            self._connected = False
            self._last_status.connected = False
            self._fail_all_pending("WebSocket connection closed by device")

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if not self._connected or self._ws is None:
            raise TransportError("WebSocket transport is not connected", retryable=True, code="not_connected")
        async with self._send_lock:
            await self._ws.send(json.dumps(payload))

    async def heartbeat(self) -> DeviceStatus:
        if not self._connected or self._ws is None:
            return await self.connect() if self._ws is None else self._last_status
        req_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_heartbeats[req_id] = fut
        t0 = time.perf_counter()
        try:
            await self._send_json({"type": "heartbeat", "request_id": req_id, "timestamp": time.time()})
            data = await asyncio.wait_for(fut, timeout=self.config.timeout_ms / 1000.0)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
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
                device_id=str(data.get("device_id", "ws-device")),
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
            self._pending_heartbeats.pop(req_id, None)
            self._connected = False
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=str(exc),
            )
            return self._last_status

    async def send_command(self, command: ServoCommand) -> CommandAck:
        attempt = 0
        payload = {"type": "command", **command.to_wire_payload()}

        while True:
            t0 = time.perf_counter()
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_acks[command.command_id] = fut
            try:
                await self._send_json(payload)
                data = await asyncio.wait_for(fut, timeout=self.config.timeout_ms / 1000.0)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                return CommandAck(
                    command_id=str(data.get("command_id", command.command_id)),
                    channel=int(data.get("channel", command.channel)),
                    status=data.get("status", "accepted"),
                    acknowledged_angle=data.get("acknowledged_angle"),
                    physically_verified=bool(data.get("physically_verified", False)),
                    simulated=bool(data.get("simulated", self._capabilities.simulated)),
                    device_timestamp=float(data.get("device_timestamp", time.time())),
                    latency_ms=elapsed_ms,
                    message=str(data.get("message", "")),
                    error_code=data.get("error_code"),
                )
            except Exception as exc:
                self._pending_acks.pop(command.command_id, None)
                if self.can_safely_retry(attempt, command):
                    attempt += 1
                    await asyncio.sleep((self.config.retry_backoff_ms / 1000.0) * attempt)
                    if not self._connected:
                        await self.connect()
                    continue
                raise TransportError(str(exc), retryable=False, code="ws_dispatch_failed") from exc

    async def send_emergency_stop(self, reason: str = "Emergency stop") -> bool:
        try:
            await self._send_json({"type": "estop", "reason": reason, "timestamp": time.time()})
            return True
        except Exception as exc:
            logger.warning("Failed sending WebSocket E-STOP: %s", exc)
            return False
