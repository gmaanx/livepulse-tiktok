"""MQTT local network transport using paho-mqtt v2 with thread-safe asyncio bridging and strict ACK parsing."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Optional

import paho.mqtt.client as mqtt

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
        self._connect_lock = asyncio.Lock()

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
            logger.warning("Ignored malformed non-JSON MQTT message on %s", msg.topic)
            return
        if not isinstance(data, dict) or not self._loop:
            return

        if msg.topic == self.topic_ack:
            cid = str(data.get("command_id", ""))
            self._loop.call_soon_threadsafe(self._resolve_ack_future, cid, data)
        elif msg.topic == self.topic_hb_res:
            hid = str(data.get("request_id", ""))
            self._loop.call_soon_threadsafe(self._resolve_hb_future, hid, data)

    def _resolve_ack_future(self, key: str, value: dict[str, Any]) -> None:
        fut = self._pending_acks.pop(key, None)
        if fut and not fut.done():
            fut.set_result(value)
        elif key:
            self.duplicate_acks_ignored += 1
            logger.debug("Ignored late or duplicate MQTT ACK for command_id=%s", key)

    def _resolve_hb_future(self, key: str, value: dict[str, Any]) -> None:
        fut = self._pending_heartbeats.pop(key, None)
        if fut and not fut.done():
            fut.set_result(value)

    async def connect(self) -> DeviceStatus:
        async with self._connect_lock:
            await self._disconnect_unlocked()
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
                await asyncio.sleep(0.05)
            except Exception as exc:
                await self._disconnect_unlocked()
                self._last_status = DeviceStatus(
                    connected=False,
                    protocol=self.protocol_name,
                    capabilities=self._capabilities,
                    error=(
                        f"Cannot connect to MQTT broker at {self.config.mqtt_host}:{self.config.mqtt_port} "
                        f"({exc}). Verify Mosquitto or local MQTT broker is running."
                    ),
                )
                return self._last_status
        return await self.heartbeat()

    async def disconnect(self) -> None:
        async with self._connect_lock:
            await self._disconnect_unlocked()

    async def _disconnect_unlocked(self) -> None:
        self._connected = False
        self._last_status.connected = False
        if self._client is not None:
            try:
                self._client.disconnect()
                self._client.loop_stop()
            except Exception:
                pass
            self._client = None
        for fut in list(self._pending_acks.values()):
            if not fut.done():
                fut.set_exception(
                    TransportError(
                        "MQTT transport disconnected while awaiting ACK; execution status is UNKNOWN.",
                        code="mqtt_disconnected",
                        outcome_unknown=True,
                        disconnected=True,
                    )
                )
        self._pending_acks.clear()
        for fut in list(self._pending_heartbeats.values()):
            if not fut.done():
                fut.set_exception(
                    TransportError(
                        "MQTT transport disconnected",
                        code="mqtt_disconnected",
                        disconnected=True,
                    )
                )
        self._pending_heartbeats.clear()

    async def heartbeat(self) -> DeviceStatus:
        if not self._connected or self._client is None:
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=f"MQTT client not connected to broker at {self.config.mqtt_host}:{self.config.mqtt_port}.",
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
            caps, status = parse_heartbeat_status(
                data,
                protocol=self.protocol_name,
                latency_ms=latency_ms,
                default_device_id="mqtt-device",
            )
            self._capabilities = caps
            self._last_status = status
            return self._last_status
        except Exception as exc:
            self._pending_heartbeats.pop(req_id, None)
            self._last_status = DeviceStatus(
                connected=False,
                protocol=self.protocol_name,
                capabilities=self._capabilities,
                error=(
                    f"No MQTT heartbeat reply on '{self.topic_hb_res}' within {self.config.timeout_ms} ms. "
                    "Verify the microcontroller/Virtual MCU is subscribed with matching topic prefix and auth_token."
                ),
            )
            return self._last_status

    async def send_command(self, command: ServoCommand) -> CommandAck:
        if not self._connected or self._client is None:
            raise TransportError(
                f"MQTT transport is not connected to {self.config.mqtt_host}:{self.config.mqtt_port}.",
                retryable=False,
                code="mqtt_not_connected",
                outcome_unknown=False,
                disconnected=True,
            )

        attempt = 0
        wire = command.to_wire_payload()
        if self.config.auth_token:
            wire["auth_token"] = self.config.auth_token

        while True:
            t0 = time.perf_counter()
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_acks[command.command_id] = fut
            published = False
            try:
                info = self._client.publish(
                    self.topic_command,
                    json.dumps(wire),
                    qos=self.config.mqtt_qos,
                )
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    raise TransportError(
                        f"MQTT publish failed (rc={info.rc}).",
                        retryable=True,
                        outcome_unknown=False,
                        disconnected=True,
                    )
                published = True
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
                    continue
                is_disconnected = bool(getattr(exc, "disconnected", False) or not self._connected)
                msg, inferred_unknown = format_transport_error(
                    exc,
                    protocol=self.protocol_name,
                    host=self.config.mqtt_host,
                    port=self.config.mqtt_port,
                    timeout_ms=self.config.timeout_ms,
                )
                outcome_unknown = (
                    exc.outcome_unknown
                    if isinstance(exc, TransportError)
                    else (published or inferred_unknown)
                )
                raise TransportError(
                    msg,
                    retryable=False,
                    code=getattr(exc, "code", "mqtt_dispatch_failed"),
                    outcome_unknown=outcome_unknown,
                    disconnected=is_disconnected,
                ) from exc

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
