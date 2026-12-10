"""
Standalone Virtual Microcontroller Simulator for LivePulse.

Simulates an 8-servo local-network IoT controller over real TCP interfaces:
- HTTP REST API: POST /api/v1/command, GET /api/v1/heartbeat, POST /api/v1/estop, GET /api/v1/status, GET /api/v1/history
- WebSocket API: /ws/device (full-duplex JSON command/ack/heartbeat/estop)
- Optional MQTT client bridge subscribing to {prefix}/command, {prefix}/estop, {prefix}/heartbeat/req

ALL responses explicitly carry `simulated: true` and `physically_verified: false` so simulated
behavior is never confused with verified physical hardware feedback.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, Optional

import paho.mqtt.client as mqtt
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

logger = logging.getLogger("livepulse.virtual_mcu")


@dataclass
class VirtualServoChannel:
    channel: int
    current_angle: float = 90.0
    target_angle: float = 90.0
    moving: bool = False
    last_command_id: Optional[str] = None
    last_updated_at: float = field(default_factory=time.time)
    commands_executed: int = 0


@dataclass
class FaultProfile:
    disconnected: bool = False
    packet_loss_rate: float = 0.0
    ack_delay_ms: int = 0
    movement_latency_ms: int = 25
    error_rate: float = 0.0


class IncomingCommand(BaseModel):
    command_id: str = Field(..., min_length=1)
    channel: int = Field(..., ge=1, le=8)
    target_angle: float = Field(..., ge=0.0, le=180.0)
    movement_duration_ms: int = Field(default=400, ge=50, le=30000)
    timestamp: float = Field(default_factory=time.time)
    expires_at: Optional[float] = None


class FaultUpdateRequest(BaseModel):
    disconnect: Optional[bool] = None
    packet_loss_rate: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    ack_delay_ms: Optional[int] = Field(default=None, ge=0, le=10000)
    movement_latency_ms: Optional[int] = Field(default=None, ge=0, le=5000)
    error_rate: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    reset_all: bool = False


class VirtualMicrocontrollerCore:
    """Stateful 8-channel virtual microcontroller core shared by HTTP, WS, and MQTT interfaces."""

    def __init__(
        self,
        *,
        device_id: str = "virtual-mcu-8ch-01",
        auth_token: str = "livepulse-local-dev-token",
        movement_latency_ms: int = 25,
        supports_idempotency: bool = True,
        max_dedup_cache: int = 5000,
        max_history: int = 1000,
    ) -> None:
        self.device_id = device_id
        self.firmware_version = "virtual-mcu-1.0.0-sim"
        self.auth_token = auth_token
        self.supports_idempotency = supports_idempotency
        self.started_at = time.time()
        self.emergency_stopped = False
        self.emergency_reason: Optional[str] = None

        self.faults = FaultProfile(movement_latency_ms=movement_latency_ms)
        self.channels: dict[int, VirtualServoChannel] = {
            ch: VirtualServoChannel(channel=ch) for ch in range(1, 9)
        }
        self._channel_locks: dict[int, asyncio.Lock] = {ch: asyncio.Lock() for ch in range(1, 9)}
        self._seen_commands: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._max_dedup_cache = max_dedup_cache
        self.history: deque[dict[str, Any]] = deque(maxlen=max_history)

        self.total_received = 0
        self.total_duplicates = 0
        self.total_errors = 0
        self.total_dropped = 0

    def check_auth(self, provided_token: Optional[str]) -> bool:
        if not self.auth_token:
            return True
        if not provided_token:
            return False
        token = provided_token.removeprefix("Bearer ").strip()
        return token == self.auth_token

    def capabilities_dict(self) -> dict[str, Any]:
        return {
            "supports_ack": True,
            "supports_heartbeat": True,
            "supports_idempotency": self.supports_idempotency,
            "supports_emergency_stop": True,
            "supports_physical_feedback": False,  # Virtual device NEVER claims physical verification
            "channels": 8,
            "simulated": True,
        }

    def heartbeat_payload(self, request_id: Optional[str] = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "device_id": self.device_id,
            "firmware_version": self.firmware_version,
            "simulated": True,
            "physically_verified": False,
            "emergency_stopped": self.emergency_stopped,
            "uptime_seconds": round(time.time() - self.started_at, 2),
            "capabilities": self.capabilities_dict(),
            "faults": {
                "disconnected": self.faults.disconnected,
                "packet_loss_rate": self.faults.packet_loss_rate,
                "ack_delay_ms": self.faults.ack_delay_ms,
                "movement_latency_ms": self.faults.movement_latency_ms,
                "error_rate": self.faults.error_rate,
            },
            "timestamp": time.time(),
        }
        if request_id is not None:
            payload["type"] = "heartbeat_ack"
            payload["request_id"] = request_id
        return payload

    def status_payload(self) -> dict[str, Any]:
        return {
            **self.heartbeat_payload(),
            "stats": {
                "total_received": self.total_received,
                "total_duplicates": self.total_duplicates,
                "total_errors": self.total_errors,
                "total_dropped": self.total_dropped,
            },
            "channels": [
                {
                    "channel": ch.channel,
                    "current_angle": ch.current_angle,
                    "target_angle": ch.target_angle,
                    "moving": ch.moving,
                    "last_command_id": ch.last_command_id,
                    "commands_executed": ch.commands_executed,
                    "simulated": True,
                }
                for ch in self.channels.values()
            ],
        }

    def update_faults(self, req: FaultUpdateRequest) -> dict[str, Any]:
        if req.reset_all:
            self.faults = FaultProfile(movement_latency_ms=self.faults.movement_latency_ms)
            self.emergency_stopped = False
            self.emergency_reason = None
        else:
            if req.disconnect is not None:
                self.faults.disconnected = req.disconnect
            if req.packet_loss_rate is not None:
                self.faults.packet_loss_rate = req.packet_loss_rate
            if req.ack_delay_ms is not None:
                self.faults.ack_delay_ms = req.ack_delay_ms
            if req.movement_latency_ms is not None:
                self.faults.movement_latency_ms = req.movement_latency_ms
            if req.error_rate is not None:
                self.faults.error_rate = req.error_rate
        return self.heartbeat_payload()

    def trigger_estop(self, reason: str = "Remote E-STOP") -> dict[str, Any]:
        self.emergency_stopped = True
        self.emergency_reason = reason
        for ch in self.channels.values():
            ch.moving = False
        return {
            "status": "stopped",
            "emergency_stopped": True,
            "reason": reason,
            "simulated": True,
            "timestamp": time.time(),
        }

    def clear_estop(self) -> None:
        self.emergency_stopped = False
        self.emergency_reason = None

    async def handle_command(self, cmd: IncomingCommand) -> Optional[dict[str, Any]]:
        """
        Process a command for one independent servo channel.
        Returns None when simulating packet loss (causing caller timeout).
        """
        self.total_received += 1

        if self.faults.disconnected:
            raise ConnectionError("Simulated device disconnection active")

        if self.faults.packet_loss_rate > 0 and random.random() < self.faults.packet_loss_rate:
            self.total_dropped += 1
            return None

        if self.faults.ack_delay_ms > 0:
            await asyncio.sleep(self.faults.ack_delay_ms / 1000.0)

        if self.faults.error_rate > 0 and random.random() < self.faults.error_rate:
            self.total_errors += 1
            err_ack = {
                "type": "ack",
                "command_id": cmd.command_id,
                "channel": cmd.channel,
                "status": "error",
                "acknowledged_angle": self.channels[cmd.channel].current_angle,
                "physically_verified": False,
                "simulated": True,
                "device_timestamp": time.time(),
                "error_code": "simulated_device_fault",
                "message": "Simulated microcontroller actuator fault",
            }
            self.history.append(err_ack)
            return err_ack

        # Stale command rejection on device side
        if cmd.expires_at is not None and time.time() >= cmd.expires_at:
            exp_ack = {
                "type": "ack",
                "command_id": cmd.command_id,
                "channel": cmd.channel,
                "status": "rejected",
                "acknowledged_angle": self.channels[cmd.channel].current_angle,
                "physically_verified": False,
                "simulated": True,
                "device_timestamp": time.time(),
                "error_code": "command_expired",
                "message": "Simulated MCU rejected expired command",
            }
            self.history.append(exp_ack)
            return exp_ack

        # Device-side idempotency / duplicate command_id detection
        if self.supports_idempotency and cmd.command_id in self._seen_commands:
            self.total_duplicates += 1
            prev = self._seen_commands[cmd.command_id]
            dup_ack = {
                **prev,
                "status": "duplicate",
                "device_timestamp": time.time(),
                "message": "Duplicate command_id ignored by virtual MCU (idempotent)",
            }
            self.history.append(dup_ack)
            return dup_ack

        # Per-channel lock ensures one servo's movement latency NEVER blocks the other 7 servos!
        async with self._channel_locks[cmd.channel]:
            ch = self.channels[cmd.channel]
            ch.target_angle = cmd.target_angle
            ch.moving = True
            ch.last_command_id = cmd.command_id

            if self.faults.movement_latency_ms > 0:
                await asyncio.sleep(self.faults.movement_latency_ms / 1000.0)

            ch.current_angle = cmd.target_angle
            ch.moving = False
            ch.commands_executed += 1
            ch.last_updated_at = time.time()

        ack = {
            "type": "ack",
            "command_id": cmd.command_id,
            "channel": cmd.channel,
            "status": "completed",
            "acknowledged_angle": cmd.target_angle,
            "physically_verified": False,
            "simulated": True,
            "device_timestamp": time.time(),
            "message": f"[SIMULATED] Servo ch {cmd.channel} moved to {cmd.target_angle} deg",
        }
        if self.supports_idempotency:
            self._seen_commands[cmd.command_id] = ack
            if len(self._seen_commands) > self._max_dedup_cache:
                self._seen_commands.popitem(last=False)
        self.history.append(ack)
        return ack


class VirtualMcuMqttBridge:
    """Connects VirtualMicrocontrollerCore to an MQTT broker over real TCP sockets."""

    def __init__(
        self,
        core: VirtualMicrocontrollerCore,
        *,
        broker_host: str = "127.0.0.1",
        broker_port: int = 1883,
        topic_prefix: str = "livepulse/mcu-01",
        username: str = "",
        password: str = "",
    ) -> None:
        self.core = core
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.topic_prefix = topic_prefix
        self.username = username
        self.password = password
        self._client: Optional[mqtt.Client] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._connected = asyncio.Event()

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._connected.clear()
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"{self.core.device_id}-{int(time.time() * 1000) % 100000}",
            protocol=mqtt.MQTTv311,
        )
        if self.username:
            client.username_pw_set(self.username, self.password)

        def on_connect(c: mqtt.Client, userdata: Any, flags: Any, rc: Any, props: Any = None) -> None:
            c.subscribe(
                [
                    (f"{self.topic_prefix}/command", 1),
                    (f"{self.topic_prefix}/estop", 1),
                    (f"{self.topic_prefix}/heartbeat/req", 0),
                ]
            )
            if self._loop:
                self._loop.call_soon_threadsafe(self._connected.set)

        def on_message(c: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
            if not self._loop:
                return
            try:
                data = json.loads(msg.payload.decode("utf-8"))
            except Exception:
                return
            self._loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self._handle_mqtt(msg.topic, data))
            )

        client.on_connect = on_connect
        client.on_message = on_message
        self._client = client
        client.connect_async(self.broker_host, self.broker_port, keepalive=30)
        client.loop_start()
        await asyncio.wait_for(self._connected.wait(), timeout=5.0)
        await asyncio.sleep(0.05)

    async def _handle_mqtt(self, topic: str, data: dict[str, Any]) -> None:
        if not self._client:
            return
        if not self.core.check_auth(data.get("auth_token")):
            return
        if self.core.faults.disconnected:
            return

        if topic == f"{self.topic_prefix}/heartbeat/req":
            req_id = str(data.get("request_id", ""))
            resp = self.core.heartbeat_payload(request_id=req_id)
            self._client.publish(f"{self.topic_prefix}/heartbeat/res", json.dumps(resp), qos=0)
        elif topic == f"{self.topic_prefix}/estop":
            self.core.trigger_estop(str(data.get("reason", "MQTT E-STOP")))
        elif topic == f"{self.topic_prefix}/command":
            try:
                cmd = IncomingCommand.model_validate(data)
                ack = await self.core.handle_command(cmd)
                if ack is not None:
                    self._client.publish(f"{self.topic_prefix}/ack", json.dumps(ack), qos=1)
            except Exception as exc:
                logger.debug("Virtual MCU MQTT command error: %s", exc)

    async def stop(self) -> None:
        if self._client:
            try:
                self._client.disconnect()
                self._client.loop_stop()
            except Exception:
                pass
            self._client = None


def create_virtual_mcu_app(core: Optional[VirtualMicrocontrollerCore] = None) -> FastAPI:
    mcu = core or VirtualMicrocontrollerCore(
        auth_token=os.getenv("SIMULATOR_AUTH_TOKEN", "livepulse-local-dev-token"),
        movement_latency_ms=int(os.getenv("SIMULATOR_MOVEMENT_LATENCY_MS", "25")),
    )
    app = FastAPI(title="LivePulse Virtual Microcontroller (SIMULATED)", version="1.0.0")
    app.state.mcu = mcu

    def _require_auth(request: Request) -> None:
        token = request.headers.get("X-LivePulse-Token") or request.headers.get("Authorization")
        if not mcu.check_auth(token):
            raise HTTPException(status_code=401, detail="Invalid device auth token")

    @app.get("/api/v1/heartbeat")
    async def heartbeat(request: Request) -> dict[str, Any]:
        _require_auth(request)
        if mcu.faults.disconnected:
            raise HTTPException(status_code=503, detail="Simulated device disconnected")
        if mcu.faults.ack_delay_ms > 0:
            await asyncio.sleep(mcu.faults.ack_delay_ms / 1000.0)
        return mcu.heartbeat_payload()

    @app.get("/api/v1/status")
    async def status(request: Request) -> dict[str, Any]:
        _require_auth(request)
        return mcu.status_payload()

    @app.get("/api/v1/history")
    async def history(request: Request, limit: int = 100) -> list[dict[str, Any]]:
        _require_auth(request)
        return list(mcu.history)[-limit:]

    @app.post("/api/v1/command")
    async def command(body: IncomingCommand, request: Request) -> dict[str, Any]:
        _require_auth(request)
        if mcu.faults.disconnected:
            raise HTTPException(status_code=503, detail="Simulated device disconnected")
        ack = await mcu.handle_command(body)
        if ack is None:
            # Simulate dropped packet by hanging past normal client timeout
            await asyncio.sleep(15.0)
            raise HTTPException(status_code=504, detail="Simulated packet drop")
        return ack

    @app.post("/api/v1/estop")
    async def estop(request: Request) -> dict[str, Any]:
        _require_auth(request)
        body = {}
        try:
            body = await request.json()
        except Exception:
            pass
        return mcu.trigger_estop(str(body.get("reason", "HTTP E-STOP")))

    @app.post("/api/v1/sim/faults")
    async def set_faults(body: FaultUpdateRequest, request: Request) -> dict[str, Any]:
        _require_auth(request)
        return mcu.update_faults(body)

    @app.websocket("/ws/device")
    async def ws_device(websocket: WebSocket) -> None:
        token = (
            websocket.query_params.get("token")
            or websocket.headers.get("X-LivePulse-Token")
            or websocket.headers.get("Authorization")
        )
        if not mcu.check_auth(token):
            await websocket.close(code=1008, reason="Unauthorized")
            return
        await websocket.accept()
        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                msg_type = msg.get("type")
                if mcu.faults.disconnected:
                    await websocket.close(code=1011, reason="Simulated disconnect")
                    return
                if msg_type == "heartbeat":
                    if mcu.faults.ack_delay_ms > 0:
                        await asyncio.sleep(mcu.faults.ack_delay_ms / 1000.0)
                    await websocket.send_text(
                        json.dumps(mcu.heartbeat_payload(request_id=str(msg.get("request_id", ""))))
                    )
                elif msg_type == "estop":
                    resp = mcu.trigger_estop(str(msg.get("reason", "WS E-STOP")))
                    await websocket.send_text(json.dumps({"type": "estop_ack", **resp}))
                elif msg_type == "command":
                    cmd = IncomingCommand.model_validate(msg)
                    ack = await mcu.handle_command(cmd)
                    if ack is not None:
                        await websocket.send_text(json.dumps(ack))
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.debug("Virtual MCU WebSocket closed: %s", exc)

    return app


app = create_virtual_mcu_app()


def main() -> None:
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="LivePulse Standalone Virtual Microcontroller")
    parser.add_argument("--host", default=os.getenv("SIMULATOR_HTTP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("SIMULATOR_HTTP_PORT", "9001")))
    parser.add_argument("--token", default=os.getenv("SIMULATOR_AUTH_TOKEN", "livepulse-local-dev-token"))
    parser.add_argument("--latency-ms", type=int, default=int(os.getenv("SIMULATOR_MOVEMENT_LATENCY_MS", "25")))
    parser.add_argument("--mqtt", action="store_true", default=os.getenv("SIMULATOR_MQTT_ENABLED", "false").lower() == "true")
    parser.add_argument("--mqtt-host", default=os.getenv("SIMULATOR_MQTT_HOST", "127.0.0.1"))
    parser.add_argument("--mqtt-port", type=int, default=int(os.getenv("SIMULATOR_MQTT_PORT", "1883")))
    parser.add_argument("--mqtt-prefix", default=os.getenv("LIVEPULSE_MQTT_TOPIC_PREFIX", "livepulse/mcu-01"))
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    core = VirtualMicrocontrollerCore(
        auth_token=args.token,
        movement_latency_ms=args.latency_ms,
    )
    mcu_app = create_virtual_mcu_app(core)

    if args.mqtt:
        bridge = VirtualMcuMqttBridge(
            core,
            broker_host=args.mqtt_host,
            broker_port=args.mqtt_port,
            topic_prefix=args.mqtt_prefix,
        )

        @mcu_app.on_event("startup")
        async def _start_mqtt() -> None:
            await bridge.start()

        @mcu_app.on_event("shutdown")
        async def _stop_mqtt() -> None:
            await bridge.stop()

    uvicorn.run(mcu_app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
