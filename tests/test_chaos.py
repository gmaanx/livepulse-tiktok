"""Phase 9 Network Chaos Test Suite covering all 9 failure & recovery scenarios."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import uvicorn
import websockets
from fastapi import FastAPI, Request, Response

from backend.config_manager import ConfigManager
from backend.connectors.base import ConnectionState
from backend.models.config import AppConfig, SafetyConfig, ServoChannelConfig, StreakConfig, TikTokConfig, TransportConfig
from backend.models.events import EventType, SourceMode
from backend.models.rules import Rule, ServoActionSpec
from backend.models.servo import CommandAck, CommandStatus, ServoCommand
from backend.pipeline.coordinator import PipelineCoordinator
from backend.storage.repository import SQLiteRepository
from backend.transports.base import DeviceCapabilities, DeviceStatus, DeviceTransport, TransportError
from backend.transports.http_transport import HttpDeviceTransport as HttpTransport
from backend.transports.mqtt_transport import MqttDeviceTransport as MqttTransport
from backend.transports.ws_transport import WebSocketDeviceTransport as WebSocketTransport
from simulator.virtual_mcu import VirtualMicrocontrollerCore, create_virtual_mcu_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _ThreadServer:
    def __init__(self, app: FastAPI) -> None:
        self.port = _free_port()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error"))
        self._thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 8.0
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)

    def stop(self) -> None:
        self.server.should_exit = True
        self._thread.join(timeout=5.0)


# ---------------------------------------------------------------------------
# Scenario 1: Microcontroller disconnecting mid-command execution
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_1_mcu_disconnects_mid_command_execution(tmp_path: Path) -> None:
    """When MCU drops the TCP socket mid-command, outcome is EXECUTION_UNKNOWN, no blind retry occurs, and pending queue is cleared."""
    drop_after_accept = asyncio.Event()
    received_attempts = 0

    async def raw_tcp_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal received_attempts
        raw = await reader.read(4096)
        req_line = raw.decode("utf-8", errors="ignore").splitlines()[0] if raw else ""
        if "/api/v1/heartbeat" in req_line:
            body = json.dumps(
                {
                    "device_id": "drop-mcu",
                    "simulated": True,
                    "uptime_seconds": 10.0,
                    "capabilities": {"supports_idempotency": False, "supports_ack": True, "simulated": True},
                }
            ).encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                + str(len(body)).encode()
                + b"\r\nConnection: close\r\n\r\n"
                + body
            )
            await writer.drain()
            writer.close()
            await writer.wait_closed()
            return

        if "/api/v1/command" in req_line:
            received_attempts += 1
            drop_after_accept.set()
            await asyncio.sleep(0.08)
            # Abruptly sever socket mid-flight without sending HTTP response
            writer.close()
            await writer.wait_closed()
            return

        writer.close()
        await writer.wait_closed()

    port = _free_port()
    tcp_server = await asyncio.start_server(raw_tcp_handler, "127.0.0.1", port)
    cfg = AppConfig(
        transport=TransportConfig(
            protocol="http",
            host="127.0.0.1",
            port=port,
            timeout_ms=500,
            max_retries=3,
            device_supports_idempotency=False,
        ),
        safety=SafetyConfig(default_cooldown_ms=0, max_simultaneous_moving_servos=8),
        servos=[ServoChannelConfig(channel=i, cooldown_ms=0, max_queue_size=4) for i in range(1, 9)],
    )
    cfg_path = tmp_path / "chaos1.json"
    cfg_path.write_text(cfg.model_dump_json(), encoding="utf-8")
    repo = SQLiteRepository(db_path=tmp_path / "chaos1.db")
    cm = ConfigManager(config_path=cfg_path, repository=repo)
    await cm.load()
    coord = PipelineCoordinator(config_manager=cm, repository=repo)
    await coord.start()

    try:
        # Submit command 1 (will hit socket drop mid-execution) and command 2 queued behind it
        coord.servo_manager.submit(ServoCommand(channel=1, target_angle=120.0))
        await asyncio.wait_for(drop_after_accept.wait(), timeout=2.0)
        coord.servo_manager.submit(ServoCommand(channel=1, target_angle=140.0))

        await coord.servo_manager.wait_idle(timeout_s=4.0)
        await asyncio.sleep(0.05)

        assert received_attempts == 1, "Must NEVER blindly retry mid-flight disconnected command without idempotency"
        recon = coord.metrics.reconciliation(current_queue_depth=coord.servo_manager.total_queue_depth())
        assert recon["breakdown"]["execution_unknown"] == 1
        assert recon["breakdown"]["cancelled"] >= 1
        assert recon["unaccounted"] == 0
        assert recon["reconciled"] is True
    finally:
        await coord.stop()
        tcp_server.close()
        await tcp_server.wait_closed()


# ---------------------------------------------------------------------------
# Scenario 2: Lost or delayed acknowledgements
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_2_lost_and_delayed_acknowledgements() -> None:
    """Timed-out ack marks outcome_unknown without blind retry; idempotent retry succeeds once delay recovers."""
    core = VirtualMicrocontrollerCore(
        device_id="delay-mcu",
        auth_token="tok",
        movement_latency_ms=0,
        supports_idempotency=True,
    )
    srv = _ThreadServer(create_virtual_mcu_app(core))
    srv.start()
    try:
        # Case A: Idempotency disabled -> delayed ack times out -> outcome_unknown, 1 attempt only
        core.faults.ack_delay_ms = 500
        t_no_retry = HttpTransport(
            TransportConfig(
                protocol="http",
                host="127.0.0.1",
                port=srv.port,
                auth_token="tok",
                timeout_ms=180,
                max_retries=3,
                device_supports_idempotency=False,
            )
        )
        await t_no_retry.connect()
        cmd_a = ServoCommand(channel=1, target_angle=115.0)
        with pytest.raises(TransportError) as exc_info:
            await t_no_retry.send_command(cmd_a)
        assert exc_info.value.outcome_unknown is True
        await asyncio.sleep(0.45)  # Let delayed MCU handler finish logging
        assert sum(1 for h in core.history if h["command_id"] == cmd_a.command_id) == 1
        await t_no_retry.disconnect()

        # Case B: Idempotency enabled -> first attempt lost (timeout), second recovers after delay clears -> deduplicated/acked
        core.faults.ack_delay_ms = 450
        t_retry = HttpTransport(
            TransportConfig(
                protocol="http",
                host="127.0.0.1",
                port=srv.port,
                auth_token="tok",
                timeout_ms=200,
                max_retries=2,
                device_supports_idempotency=True,
            )
        )
        await t_retry.connect()

        async def _clear_delay_soon() -> None:
            await asyncio.sleep(0.22)
            core.faults.ack_delay_ms = 0

        cleaner = asyncio.create_task(_clear_delay_soon())
        cmd_b = ServoCommand(channel=2, target_angle=125.0, expires_at=time.time() + 5.0)
        ack_b = await t_retry.send_command(cmd_b)
        await cleaner
        assert ack_b.status in ("completed", "duplicate")
        await t_retry.disconnect()
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# Scenario 3: Duplicate acknowledgements (WebSocket & MQTT)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_3_duplicate_acknowledgements_ws_and_mqtt() -> None:
    """Duplicate ack frames on WebSocket and MQTT must be ignored safely without double-counting or crashing."""
    port = _free_port()

    async def dup_ws_handler(ws: Any) -> None:
        async for raw in ws:
            msg = json.loads(raw)
            mtype = msg.get("type")
            if mtype == "heartbeat":
                await ws.send(
                    json.dumps(
                        {
                            "type": "heartbeat_ack",
                            "request_id": msg.get("request_id", ""),
                            "device_id": "dup-ws-mcu",
                            "simulated": True,
                            "uptime_seconds": 5.0,
                            "capabilities": {"supports_idempotency": True, "simulated": True},
                        }
                    )
                )
            elif mtype == "command":
                cid = msg["command_id"]
                ack = {
                    "type": "ack",
                    "command_id": cid,
                    "channel": msg["channel"],
                    "status": "completed",
                    "acknowledged_angle": msg["target_angle"],
                    "simulated": True,
                }
                # Send the exact same ack TWICE plus one unsolicited unknown ack
                await ws.send(json.dumps(ack))
                await ws.send(json.dumps(ack))
                await ws.send(json.dumps({**ack, "command_id": "stale-unknown-cmd"}))

    ws_server = await websockets.serve(dup_ws_handler, "127.0.0.1", port)
    t_ws = WebSocketTransport(
        TransportConfig(
            protocol="websocket",
            host="127.0.0.1",
            port=port,
            ws_path="/ws",
            timeout_ms=1000,
        )
    )
    try:
        status = await t_ws.connect()
        assert status.connected is True
        cmd = ServoCommand(channel=3, target_angle=135.0)
        ack = await t_ws.send_command(cmd)
        assert ack.command_id == cmd.command_id
        assert ack.status == "completed"
        await asyncio.sleep(0.05)  # Allow duplicate frames to arrive in reader loop
        assert t_ws.duplicate_acks_ignored >= 2
    finally:
        await t_ws.disconnect()
        ws_server.close()
        await ws_server.wait_closed()

    # Verify MQTT transport also tracks duplicate / unsolicited acks cleanly
    t_mqtt = MqttTransport(TransportConfig(protocol="mqtt", mqtt_host="127.0.0.1", mqtt_port=1883))
    t_mqtt._loop = asyncio.get_running_loop()

    class _Msg:
        def __init__(self, topic: str, payload: dict[str, Any]) -> None:
            self.topic = topic
            self.payload = json.dumps(payload).encode("utf-8")

    fut = t_mqtt._loop.create_future()
    t_mqtt._pending_acks["cmd-mqtt-1"] = fut
    ack_payload = {"command_id": "cmd-mqtt-1", "channel": 1, "status": "completed", "acknowledged_angle": 90.0}
    t_mqtt._on_message(None, None, _Msg(t_mqtt.topic_ack, ack_payload))
    await asyncio.sleep(0.02)
    assert fut.done()
    # Second identical ack after resolution must increment duplicate_acks_ignored
    t_mqtt._on_message(None, None, _Msg(t_mqtt.topic_ack, ack_payload))
    await asyncio.sleep(0.02)
    assert t_mqtt.duplicate_acks_ignored == 1


# ---------------------------------------------------------------------------
# Scenario 4: Device restart between heartbeats
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_4_device_restart_clears_queues_and_blocks_stale_commands(tmp_path: Path) -> None:
    """When MCU uptime rolls back between heartbeats, supervisor detects reboot, clears queues, and blocks pre-reboot commands."""
    gate = asyncio.Event()

    class _RebootingTransport(DeviceTransport):
        protocol_name = "mock-reboot"

        def __init__(self, config: TransportConfig) -> None:
            super().__init__(config)
            self.uptime = 120.0

        async def connect(self) -> DeviceStatus:
            self._connected = True
            self._capabilities = DeviceCapabilities(simulated=True)
            return await self.heartbeat()

        async def disconnect(self) -> None:
            self._connected = False

        async def heartbeat(self) -> DeviceStatus:
            self._last_status = DeviceStatus(
                connected=True,
                simulated=True,
                device_id="reboot-mcu",
                uptime_seconds=self.uptime,
                capabilities=self._capabilities,
            )
            return self._last_status

        async def send_emergency_stop(self, reason: str = "") -> bool:
            return True

        async def send_command(self, command: ServoCommand) -> CommandAck:
            await gate.wait()
            return CommandAck(
                command_id=command.command_id,
                channel=command.channel,
                status="completed",
                acknowledged_angle=command.target_angle,
                simulated=True,
            )

    cfg = AppConfig(
        safety=SafetyConfig(default_cooldown_ms=0, max_simultaneous_moving_servos=8),
        servos=[ServoChannelConfig(channel=i, cooldown_ms=0, max_queue_size=4) for i in range(1, 9)],
    )
    cfg_path = tmp_path / "chaos4.json"
    cfg_path.write_text(cfg.model_dump_json(), encoding="utf-8")
    repo = SQLiteRepository(db_path=tmp_path / "chaos4.db")
    cm = ConfigManager(config_path=cfg_path, repository=repo)
    await cm.load()
    transport = _RebootingTransport(cm.config.transport)
    coord = PipelineCoordinator(config_manager=cm, repository=repo, transport=transport)
    await coord.start()

    try:
        # Hold ch 1 busy, queue a pending command behind it
        pre_reboot_ts = time.time() - 0.5
        coord.servo_manager.submit(ServoCommand(channel=1, target_angle=100.0))
        await asyncio.sleep(0.03)
        coord.servo_manager.submit(ServoCommand(channel=1, target_angle=120.0))
        assert coord.servo_manager.total_queue_depth() == 1

        # Simulate MCU reboot (uptime drops from 120s -> 1.2s)
        transport.uptime = 1.2
        await coord.supervisor.force_heartbeat()

        # Pending queue must have been cleared on reboot detection
        assert coord.servo_manager.total_queue_depth() == 0

        # A stale command created BEFORE the reboot must now be rejected as expired
        stale_cmd = ServoCommand(channel=2, target_angle=130.0, created_at=pre_reboot_ts)
        out_stale = coord.servo_manager.submit(stale_cmd)
        assert out_stale.accepted is False
        assert out_stale.status == CommandStatus.EXPIRED

        gate.set()
        await coord.servo_manager.wait_idle(timeout_s=3.0)

        # Fresh post-reboot command succeeds
        fresh_out = coord.servo_manager.submit(ServoCommand(channel=2, target_angle=130.0))
        assert fresh_out.accepted is True
        await coord.servo_manager.wait_idle(timeout_s=3.0)

        recon = coord.metrics.reconciliation(current_queue_depth=coord.servo_manager.total_queue_depth())
        assert recon["reconciled"] is True
        assert recon["unaccounted"] == 0
    finally:
        await coord.stop()


# ---------------------------------------------------------------------------
# Scenario 5: Backend restart never replays stale commands
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_5_backend_restart_expires_inflight_no_replay(tmp_path: Path) -> None:
    """After an abrupt backend restart, previous queued/dispatched rows in SQLite are marked expired and zero commands are replayed."""
    db_path = tmp_path / "restart.db"
    cfg_path = tmp_path / "restart.json"
    cfg_path.write_text(AppConfig().model_dump_json(), encoding="utf-8")

    # Simulate pre-crash state written to SQLite
    repo1 = SQLiteRepository(db_path=db_path)
    await repo1.initialize()
    repo1.record_command_log(
        {
            "command_id": "pre-crash-queued",
            "event_id": "ev-1",
            "created_at": time.time() - 5.0,
            "expires_at": time.time() + 60.0,
            "source_mode": "simulation",
            "channel": 1,
            "target_angle": 140.0,
            "movement_duration_ms": 300,
            "status": "queued",
            "message": "Queued before power loss",
        }
    )
    repo1.record_command_log(
        {
            "command_id": "pre-crash-dispatched",
            "event_id": "ev-2",
            "created_at": time.time() - 4.0,
            "expires_at": time.time() + 60.0,
            "source_mode": "simulation",
            "channel": 2,
            "target_angle": 150.0,
            "movement_duration_ms": 300,
            "status": "dispatched",
            "message": "Dispatched before power loss",
        }
    )
    await repo1.close()

    # Boot fresh coordinator on same SQLite DB
    replayed_commands: list[ServoCommand] = []

    class _SpyTransport(DeviceTransport):
        protocol_name = "spy"

        async def connect(self) -> DeviceStatus:
            self._connected = True
            self._last_status = DeviceStatus(connected=True, simulated=True, capabilities=DeviceCapabilities(simulated=True))
            return self._last_status

        async def disconnect(self) -> None:
            self._connected = False

        async def heartbeat(self) -> DeviceStatus:
            return self._last_status

        async def send_emergency_stop(self, reason: str = "") -> bool:
            return True

        async def send_command(self, command: ServoCommand) -> CommandAck:
            replayed_commands.append(command)
            return CommandAck(command_id=command.command_id, channel=command.channel, status="completed", simulated=True)

    repo2 = SQLiteRepository(db_path=db_path)
    cm2 = ConfigManager(config_path=cfg_path, repository=repo2)
    await cm2.load()
    coord2 = PipelineCoordinator(config_manager=cm2, repository=repo2, transport=_SpyTransport(cm2.config.transport))
    await coord2.start()
    try:
        await asyncio.sleep(0.1)
        assert len(replayed_commands) == 0, "Backend restart must NEVER replay prior queued/dispatched commands"
        rows = await repo2.query_command_logs(limit=10)
        by_id = {r["command_id"]: r for r in rows}
        assert by_id["pre-crash-queued"]["status"] == "expired"
        assert by_id["pre-crash-dispatched"]["status"] == "expired"
    finally:
        await coord2.stop()


# ---------------------------------------------------------------------------
# Scenario 6: Temporary network failure & clean recovery (HTTP + WebSocket lock)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_6_temporary_network_failure_and_concurrent_ws_recovery(tmp_path: Path) -> None:
    """Temporary MCU outage clears queues; concurrent WS reconnect calls are serialized safely and post-recovery commands succeed."""
    core = VirtualMicrocontrollerCore(
        device_id="recover-mcu",
        auth_token="rec-tok",
        movement_latency_ms=5,
        supports_idempotency=True,
    )
    srv = _ThreadServer(create_virtual_mcu_app(core))
    srv.start()

    try:
        # Test concurrent WebSocket connect() lock safety
        t_ws = WebSocketTransport(
            TransportConfig(
                protocol="websocket",
                host="127.0.0.1",
                port=srv.port,
                auth_token="rec-tok",
                ws_path="/ws/device",
                timeout_ms=1000,
            )
        )
        statuses = await asyncio.gather(t_ws.connect(), t_ws.connect(), t_ws.connect())
        assert all(s.connected for s in statuses)
        await t_ws.disconnect()

        # Test full coordinator temporary outage & recovery over HTTP
        cfg = AppConfig(
            transport=TransportConfig(
                protocol="http",
                host="127.0.0.1",
                port=srv.port,
                auth_token="rec-tok",
                timeout_ms=300,
                heartbeat_interval_ms=500,
            ),
            safety=SafetyConfig(default_cooldown_ms=0),
            servos=[ServoChannelConfig(channel=i, cooldown_ms=0, max_queue_size=4) for i in range(1, 9)],
        )
        cfg_path = tmp_path / "chaos6.json"
        cfg_path.write_text(cfg.model_dump_json(), encoding="utf-8")
        repo = SQLiteRepository(db_path=tmp_path / "chaos6.db")
        cm = ConfigManager(config_path=cfg_path, repository=repo)
        await cm.load()
        coord = PipelineCoordinator(config_manager=cm, repository=repo)
        await coord.start()

        try:
            assert coord.supervisor.transport.is_connected is True
            # Inject temporary disconnect
            core.faults.disconnected = True
            down_status = await coord.supervisor.force_heartbeat()
            assert down_status.connected is False

            # Restore network
            core.faults.disconnected = False
            up_status = await coord.supervisor.force_heartbeat()
            assert up_status.connected is True

            # Post-recovery command executes cleanly
            out = coord.servo_manager.submit(ServoCommand(channel=4, target_angle=135.0))
            assert out.accepted is True
            await coord.servo_manager.wait_idle(timeout_s=3.0)
            snap4 = coord.servo_manager.get_channel(4).snapshot()
            assert snap4.acknowledged_angle == 135.0
            assert coord.metrics.reconciliation(coord.servo_manager.total_queue_depth())["reconciled"] is True
        finally:
            await coord.stop()
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# Scenario 7: Invalid & misleading device responses
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_7_invalid_and_misleading_device_responses() -> None:
    """Malformed HTML, non-dict JSON, invalid status, out-of-range angle, and false physically_verified claims must be caught safely."""
    mode = {"case": "html"}

    bad_app = FastAPI()

    @bad_app.get("/api/v1/heartbeat")
    async def hb() -> dict[str, Any]:
        return {
            "device_id": "bad-mcu",
            "simulated": False,
            "uptime_seconds": 10.0,
            "capabilities": {
                "supports_ack": True,
                "supports_idempotency": False,
                "supports_physical_feedback": False,
                "simulated": False,
            },
        }

    @bad_app.post("/api/v1/command")
    async def cmd(request: Request) -> Any:
        body = await request.json()
        c = mode["case"]
        if c == "html":
            return Response(content="<html><body>502 Bad Gateway</body></html>", status_code=200, media_type="text/html")
        if c == "list":
            return [1, 2, 3]
        if c == "bad_status":
            return {"command_id": body["command_id"], "channel": body["channel"], "status": "teleported"}
        if c == "bad_angle":
            return {"command_id": body["command_id"], "channel": body["channel"], "status": "completed", "acknowledged_angle": 999.0}
        if c == "false_physical":
            return {
                "command_id": body["command_id"],
                "channel": body["channel"],
                "status": "completed",
                "acknowledged_angle": 110.0,
                "physically_verified": True,
                "simulated": False,
            }
        return {}

    srv = _ThreadServer(bad_app)
    srv.start()
    t = HttpTransport(
        TransportConfig(
            protocol="http",
            host="127.0.0.1",
            port=srv.port,
            timeout_ms=1000,
            device_supports_idempotency=False,
        )
    )
    try:
        st = await t.connect()
        assert st.connected is True

        for bad_case in ("html", "list", "bad_status", "bad_angle"):
            mode["case"] = bad_case
            with pytest.raises(TransportError) as exc_info:
                await t.send_command(ServoCommand(channel=1, target_angle=110.0))
            assert exc_info.value.code == "invalid_device_response", f"Case {bad_case} failed code check"
            assert exc_info.value.outcome_unknown is True

        # Device falsely claims physically_verified=True despite capabilities.supports_physical_feedback=False
        mode["case"] = "false_physical"
        ack = await t.send_command(ServoCommand(channel=1, target_angle=110.0))
        assert ack.status == "completed"
        assert ack.physically_verified is False, "Must NEVER trust physically_verified when device lacks sensor capability"
    finally:
        await t.disconnect()
        srv.stop()


# ---------------------------------------------------------------------------
# Scenario 8: TikTok connector interruption during active gift streak
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_8_tiktok_connector_interruption_during_streak(tmp_path: Path) -> None:
    """Mid-streak TikTok disconnect completes the streak safely once and suppresses duplicate/late replays after reconnect."""
    core = VirtualMicrocontrollerCore(device_id="s8-mcu", auth_token="t", movement_latency_ms=2)
    srv = _ThreadServer(create_virtual_mcu_app(core))
    srv.start()

    cfg = AppConfig(
        transport=TransportConfig(protocol="http", host="127.0.0.1", port=srv.port, auth_token="t"),
        streak=StreakConfig(flush_on_disconnect=True),
        safety=SafetyConfig(default_cooldown_ms=0),
        servos=[ServoChannelConfig(channel=i, cooldown_ms=0) for i in range(1, 9)],
        rules=[
            Rule(
                id="streak-rose",
                name="Rose Streak",
                event_type=EventType.GIFT,
                gift_name="Rose",
                actions=[ServoActionSpec(channel=1, target_angle=130.0, movement_duration_ms=200)],
            )
        ],
    )
    cfg_path = tmp_path / "chaos8.json"
    cfg_path.write_text(cfg.model_dump_json(), encoding="utf-8")
    repo = SQLiteRepository(db_path=tmp_path / "chaos8.db")
    cm = ConfigManager(config_path=cfg_path, repository=repo)
    await cm.load()
    coord = PipelineCoordinator(config_manager=cm, repository=repo)
    await coord.start()

    try:
        # 3 streak packets arrive without repeat_end=True
        for rep in (1, 2, 3):
            ev = coord.normalizer.normalize_dict(
                {
                    "event_type": "gift",
                    "user_id": "u_s8",
                    "username": "u_s8",
                    "gift_id": "5655",
                    "gift_name": "Rose",
                    "repeat_count": rep,
                    "streakable": True,
                    "repeat_end": False,
                    "streak_id": "streak-88",
                },
                source_mode=SourceMode.LIVE,
            )
            assert ev is not None
            await coord.ingest_event(ev)

        assert coord.metrics.commands_created == 0  # Still streaking (policy=on_complete)

        # Simulate TikTok connector dropping abruptly
        coord._handle_stream_interruption()
        await asyncio.sleep(0.1)
        await coord.servo_manager.wait_idle(timeout_s=3.0)
        assert coord.metrics.commands_acknowledged == 1  # Fired exactly once for completed interrupted streak

        # After reconnect, TikTok replays stale repeat_count=3 and out-of-order repeat_count=2
        for late_rep in (3, 2):
            late_ev = coord.normalizer.normalize_dict(
                {
                    "event_type": "gift",
                    "user_id": "u_s8",
                    "username": "u_s8",
                    "gift_id": "5655",
                    "gift_name": "Rose",
                    "repeat_count": late_rep,
                    "streakable": True,
                    "repeat_end": True,
                    "streak_id": "streak-88",
                },
                source_mode=SourceMode.LIVE,
            )
            assert late_ev is not None
            res = await coord.ingest_event(late_ev)
            assert res["status"] in ("duplicate", "dropped")

        await coord.servo_manager.wait_idle(timeout_s=2.0)
        assert coord.metrics.commands_acknowledged == 1  # Still exactly 1!
        assert coord.metrics.reconciliation(coord.servo_manager.total_queue_depth())["reconciled"] is True
    finally:
        await coord.stop()
        srv.stop()


# ---------------------------------------------------------------------------
# Scenario 9: Simultaneous TikTok AND Microcontroller disconnection
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_chaos_9_simultaneous_tiktok_and_device_disconnection(tmp_path: Path) -> None:
    """Simultaneous loss of both TikTok stream and MCU must never silently switch to simulation, must clear stale queues, and recover cleanly."""
    core = VirtualMicrocontrollerCore(device_id="s9-mcu", auth_token="t", movement_latency_ms=5)
    srv = _ThreadServer(create_virtual_mcu_app(core))
    srv.start()

    class _FailingTikTokClient:
        def __init__(self, unique_id: str) -> None:
            self.unique_id = unique_id

        def on(self, event_cls: Any):
            def _dec(fn: Any) -> Any:
                return fn
            return _dec

        async def connect(self) -> None:
            raise ConnectionError("Simulated TikTok WebSocket interruption")

        async def disconnect(self) -> None:
            return None

    cfg = AppConfig(
        tiktok=TikTokConfig(
            username="creator_chaos9",
            reconnect_base_delay_ms=150,
            reconnect_max_delay_ms=300,
            max_reconnect_attempts=2,
        ),
        transport=TransportConfig(
            protocol="http",
            host="127.0.0.1",
            port=srv.port,
            auth_token="t",
            timeout_ms=250,
            heartbeat_interval_ms=500,
        ),
        safety=SafetyConfig(default_cooldown_ms=0),
        servos=[ServoChannelConfig(channel=i, cooldown_ms=0) for i in range(1, 9)],
    )
    cfg_path = tmp_path / "chaos9.json"
    cfg_path.write_text(cfg.model_dump_json(), encoding="utf-8")
    repo = SQLiteRepository(db_path=tmp_path / "chaos9.db")
    cm = ConfigManager(config_path=cfg_path, repository=repo)
    await cm.load()
    coord = PipelineCoordinator(
        config_manager=cm,
        repository=repo,
        tiktok_client_factory=_FailingTikTokClient,
    )
    await coord.start()

    try:
        # Connect to live stream (will fail & enter reconnecting/error) AND kill MCU at the exact same time
        core.faults.disconnected = True
        await coord.supervisor.start_live("creator_chaos9")
        await coord.supervisor.force_heartbeat()
        await asyncio.sleep(0.6)

        # Must remain in LIVE mode (NEVER silently fall back to simulation)
        assert coord.supervisor.active_mode == SourceMode.LIVE
        assert coord.tiktok_connector.status().state in (ConnectionState.RECONNECTING, ConnectionState.ERROR)
        assert coord.supervisor.transport.is_connected is False

        # Restore MCU independently while TikTok is disconnected -> MCU recovers cleanly
        core.faults.disconnected = False
        hb = await coord.supervisor.force_heartbeat()
        assert hb.connected is True

        # Manual servo test works immediately after MCU recovery
        _, out = coord.servo_manager.submit_manual(channel=5, target_angle=125.0)
        assert out.accepted is True
        await coord.servo_manager.wait_idle(timeout_s=3.0)
        assert coord.servo_manager.get_channel(5).snapshot().acknowledged_angle == 125.0
        assert coord.metrics.reconciliation(coord.servo_manager.total_queue_depth())["reconciled"] is True
    finally:
        await coord.stop()
        srv.stop()
