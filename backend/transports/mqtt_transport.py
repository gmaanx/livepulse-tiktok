"""MQTT local network transport using paho-mqtt v2 with thread-safe asyncio bridging (Windows & Linux safe)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Optional

import paho.mqtt.client as mqtt

from backend.models.config import TransportConfig
from backend.models.servo import CommandAck, ServoCommand
from backend.transports.base import (
    DeviceCapabilities,
    DeviceStatus,
    DeviceTransport,
    TransportError,
)

logger = logging.getLogger("livepulse.transport.mqtt")


class MqttDeviceTransport(DeviceTransport):
    protocol_name = "mqtt"

    def __init__(self, config: TransportConfig) -> None:
        super().__init__(config)
        self._client: Optional[mqtt.Client] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._connect_event: Optional[asyncio.Event] = None
        self._pending_acks: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_heartbeats: dict[str, asyncio.Future[dict[str, Any]]] = {}

    @property
    def topic_command(self) -> str:
        return f"{self.config.mqtt_topic_prefix}/command"

    @property
    def topic_ack(self) -> str:
        return f"{self.config.mqtt_topic_prefix}/ack"

    @property
    def topic_estop(self) -> str:
        return f"{self.config.mqtt_topic_prefix}/estop"

    @property
    def topic_hb_req(self) -> str:
        return f"{self.config.mqtt_topic_prefix}/heartbeat/req"

    @property
    def topic_hb_res(self) -> str:
        return f"{self.config.mqtt_topic_prefix}/heartbeat/res"

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        if reason_code == 0 or str(reason_code) == "Success":
            client.subscribe([(self.topic_ack, self.config.mqtt_qos), (self.topic_hb_res, 0)])
            self._connected = True
            if self._loop and self._connect_event:
                self._loop.call_soon_threadsafe(self._connect_event.set)
        else:
            self._connected = False
            logger.warning("MQTT broker rejected connection: %s", reason_code)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        self._connected = False
        self._last_status.connected = False

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        try:
            data = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            return
        if not self._loop:
            return

        if msg.topic == self.topic_ack:
            cid = str(data.get("command_id", ""))
            self._loop.call_soon_threadsafe(self._resolve_future, self._pending_acks, cid, data)
        elif msg.topic == self.topic_hb_res:
            hid = str(data.get("request_id", ""))
            self._loop.call_soon_threadsafe(self._resolve_future, self._pending_heartbeats, hid, data)

    @staticmethod
    def _resolve_future(
        mapping: dict[str, asyncio.Future[dict[str, Any]]],
        key: str,
        value: dict[str, Any],
    ) -> None:
        fut = mapping.pop(key, None)
        if fut and not fut.done():
            fut.set_result(value)

    async def connect(self) -> DeviceStatus:
        await self.disconnect()
        self._loop = asyncio.get_running_loop()
        self._connect_event = asyncio.Event()

        client_id = f"livepulse-backend-{uuid.uuid4().hex[:8]}"
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
        if self.config.mqtt_username:
            client.username_pw_set(self.config.mqtt_username, self.config.mqtt_password)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client

        try:
            client.connect_async(self.config.mqtt_host, self.config.mqtt_port, keepalive=30)
            client.loop_start()
            await asyncio.wait_for(
                self._connect_event.wait(),
                timeout=max(1.0, self.config.timeout_ms / 1000.0),
            )
            # Small pause so SUBACK completes before initial heartbeat
            await asyncio.sleep(0.05)
            return await self.heartbeat()
        except Exception as exc:
            await self.disconnect()
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=f"MQTT connect failed: {exc}",
            )
            return self._last_status

    async def disconnect(self) -> None:
        self._connected = False
        self._last_status.connected = False
        if self._client is not None:
            try:
                self._client.disconnect()
                self._client.loop_stop()
            except Exception:
                pass
            self._client = None
        for mapping in (self._pending_acks, self._pending_heartbeats):
            for fut in list(mapping.values()):
                if not fut.done():
                    fut.set_exception(TransportError("MQTT transport disconnected", code="mqtt_disconnected"))
            mapping.clear()

    async def heartbeat(self) -> DeviceStatus:
        if not self._connected or self._client is None:
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error="MQTT client not connected to broker",
            )
            return self._last_status

        req_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_heartbeats[req_id] = fut
        t0 = time.perf_counter()
        payload = {
            "request_id": req_id,
            "timestamp": time.time(),
            "auth_token": self.config.auth_token,
        }
        try:
            self._client.publish(self.topic_hb_req, json.dumps(payload), qos=0)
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
            self._last_status = DeviceStatus(
                connected=True,
                simulated=caps.simulated,
                device_id=str(data.get("device_id", "mqtt-device")),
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
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=f"MQTT device heartbeat timeout/error: {exc}",
            )
            return self._last_status

    async def send_command(self, command: ServoCommand) -> CommandAck:
        if not self._connected or self._client is None:
            raise TransportError("MQTT transport not connected", retryable=False, code="mqtt_not_connected")

        attempt = 0
        wire = command.to_wire_payload()
        if self.config.auth_token:
            wire["auth_token"] = self.config.auth_token

        while True:
            t0 = time.perf_counter()
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_acks[command.command_id] = fut
            try:
                info = self._client.publish(
                    self.topic_command,
                    json.dumps(wire),
                    qos=self.config.mqtt_qos,
                )
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    raise TransportError(f"MQTT publish error rc={info.rc}", retryable=True)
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
                    continue
                raise TransportError(str(exc), retryable=False, code="mqtt_dispatch_failed") from exc

    async def send_emergency_stop(self, reason: str = "Emergency stop") -> bool:
        if not self._connected or self._client is None:
            return False
        payload = {
            "reason": reason,
            "timestamp": time.time(),
            "auth_token": self.config.auth_token,
        }
        try:
            info = self._client.publish(self.topic_estop, json.dumps(payload), qos=1)
            return info.rc == mqtt.MQTT_ERR_SUCCESS
        except Exception as exc:
            logger.warning("Failed publishing MQTT E-STOP: %s", exc)
            return False
