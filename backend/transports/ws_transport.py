"""WebSocket local network transport with serialized reconnects, strict ACK parsing, and safe retries."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Optional

import websockets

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
        self._connect_lock = asyncio.Lock()

    @property
    def ws_url(self) -> str:
        token_q = f"?token={self.config.auth_token}" if self.config.auth_token else ""
        return f"ws://{self.config.host}:{self.config.port}/ws/device{token_q}"

    async def connect(self, *, force: bool = False) -> DeviceStatus:
        async with self._connect_lock:
            if not force and self._connected and self._ws is not None:
                return await self._heartbeat_connected()
            await self._disconnect_unlocked()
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
            return await self._heartbeat_connected()

    async def disconnect(self) -> None:
        async with self._connect_lock:
            await self._disconnect_unlocked()

    async def _disconnect_unlocked(self) -> None:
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
        self._fail_all_pending(
            "WebSocket link closed while awaiting response; execution status is UNKNOWN.",
            outcome_unknown=True,
        )

    def _fail_all_pending(self, reason: str, *, outcome_unknown: bool = True) -> None:
        for fut in list(self._pending_acks.values()):
            if not fut.done():
                fut.set_exception(
                    TransportError(
                        reason,
                        retryable=True,
                        code="ws_disconnected",
                        outcome_unknown=outcome_unknown,
                        disconnected=True,
                    )
                )
        self._pending_acks.clear()
        for fut in list(self._pending_heartbeats.values()):
            if not fut.done():
                fut.set_exception(
                    TransportError(
                        reason,
                        retryable=True,
                        code="ws_disconnected",
                        outcome_unknown=False,
                        disconnected=True,
                    )
                )
        self._pending_heartbeats.clear()

    async def _reader_loop(self) -> None:
        ws_ref = self._ws
        try:
            async for raw in ws_ref:
                try:
                    msg = json.loads(raw)
                except Exception:
                    logger.warning("Ignored malformed non-JSON WebSocket frame from device")
                    continue
                if not isinstance(msg, dict):
                    logger.warning("Ignored non-object WebSocket frame from device")
                    continue
                msg_type = msg.get("type")
                if msg_type == "ack":
                    cid = str(msg.get("command_id", ""))
                    fut = self._pending_acks.pop(cid, None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                    elif cid:
                        self.duplicate_acks_ignored += 1
                        logger.debug("Ignored late or duplicate WebSocket ACK for command_id=%s", cid)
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
            if self._ws is ws_ref:
                self._connected = False
                self._last_status.connected = False
                self._fail_all_pending(
                    "WebSocket connection closed by microcontroller during command execution.",
                    outcome_unknown=True,
                )

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if not self._connected or self._ws is None:
            raise TransportError(
                f"WebSocket transport to {self.config.host}:{self.config.port} is not connected.",
                retryable=True,
                code="not_connected",
                outcome_unknown=False,
                disconnected=True,
            )
        async with self._send_lock:
            await self._ws.send(json.dumps(payload))

    async def heartbeat(self) -> DeviceStatus:
        if not self._connected or self._ws is None:
            return await self.connect()
        return await self._heartbeat_connected()

    async def _heartbeat_connected(self) -> DeviceStatus:
        req_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_heartbeats[req_id] = fut
        t0 = time.perf_counter()
        try:
            await self._send_json({"type": "heartbeat", "request_id": req_id, "timestamp": time.time()})
            data = await asyncio.wait_for(fut, timeout=self.config.timeout_ms / 1000.0)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            caps, status = parse_heartbeat_status(
                data,
                protocol=self.protocol_name,
                latency_ms=latency_ms,
                default_device_id="ws-device",
            )
            self._capabilities = caps
            self._connected = True
            self._last_status = status
            return self._last_status
        except Exception as exc:
            self._pending_heartbeats.pop(req_id, None)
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
        attempt = 0
        payload = {"type": "command", **command.to_wire_payload()}

        while True:
            t0 = time.perf_counter()
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_acks[command.command_id] = fut
            sent = False
            try:
                await self._send_json(payload)
                sent = True
                data = await asyncio.wait_for(fut, timeout=self.config.timeout_ms / 1000.0)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                return parse_command_ack(
                    data,
                    command=command,
                    capabilities=self._capabilities,
                    elapsed_ms=elapsed_ms,
                )
            except Exception as exc:
                self._pending_acks.pop(command.command_id, None)
                retryable = getattr(exc, "retryable", True)
                if retryable and self.can_safely_retry(attempt, command):
                    attempt += 1
                    await asyncio.sleep((self.config.retry_backoff_ms / 1000.0) * attempt)
                    if not self._connected:
                        await self.connect()
                    continue

                is_disconnected = bool(getattr(exc, "disconnected", False) or not self._connected)
                msg, inferred_unknown = format_transport_error(
                    exc,
                    protocol=self.protocol_name,
                    host=self.config.host,
                    port=self.config.port,
                    timeout_ms=self.config.timeout_ms,
                )
                outcome_unknown = (
                    exc.outcome_unknown
                    if isinstance(exc, TransportError)
                    else (sent or inferred_unknown)
                )
                raise TransportError(
                    msg,
                    retryable=False,
                    code=getattr(exc, "code", "ws_dispatch_failed"),
                    outcome_unknown=outcome_unknown,
                    disconnected=is_disconnected,
                ) from exc

    async def send_emergency_stop(self, reason: str = "Emergency stop") -> bool:
        try:
            await self._send_json({"type": "estop", "reason": reason, "timestamp": time.time()})
            return True
        except Exception as exc:
            logger.warning("Failed sending WebSocket E-STOP: %s", exc)
            return False
