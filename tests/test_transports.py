"""Integration tests for HTTP, WebSocket, and MQTT transports over real localhost sockets."""

from __future__ import annotations

import asyncio

import pytest

from backend.models.config import TransportConfig
from backend.models.servo import ServoCommand
from backend.transports.base import TransportError
from backend.transports.http_transport import HttpDeviceTransport
from backend.transports.mqtt_transport import MqttDeviceTransport
from backend.transports.ws_transport import WebSocketDeviceTransport
from simulator.virtual_mcu import FaultUpdateRequest, VirtualMcuMqttBridge, VirtualMicrocontrollerCore


async def test_http_transport_command_dedup_faults_and_recovery(virtual_mcu_server) -> None:
    core, host, port = virtual_mcu_server
    cfg = TransportConfig(
        protocol="http",
        host=host,
        port=port,
        auth_token="test-token",
        timeout_ms=600,
        device_supports_idempotency=True,
        max_retries=2,
        retry_backoff_ms=50,
    )
    transport = HttpDeviceTransport(cfg)
    try:
        st = await transport.connect()
        assert st.connected is True
        assert st.simulated is True
        assert st.capabilities.supports_idempotency is True

        cmd = ServoCommand(channel=1, target_angle=130.0, movement_duration_ms=300)
        ack1 = await transport.send_command(cmd)
        assert ack1.status == "completed"
        assert ack1.simulated is True
        assert ack1.physically_verified is False
        assert core.channels[1].current_angle == 130.0

        # Sending identical command_id again must be deduplicated on the virtual MCU!
        ack2 = await transport.send_command(cmd)
        assert ack2.status == "duplicate"
        assert core.total_duplicates == 1

        # Simulate network disconnect -> heartbeat fails -> recover -> heartbeat succeeds
        core.update_faults(FaultUpdateRequest(disconnect=True))
        st_down = await transport.heartbeat()
        assert st_down.connected is False

        core.update_faults(FaultUpdateRequest(reset_all=True))
        st_up = await transport.heartbeat()
        assert st_up.connected is True

        # E-STOP reaches virtual MCU
        assert await transport.send_emergency_stop("HTTP E-STOP test") is True
        assert core.emergency_stopped is True
    finally:
        await transport.disconnect()


async def test_no_blind_retries_without_idempotency(virtual_mcu_server) -> None:
    core, host, port = virtual_mcu_server
    core.update_faults(FaultUpdateRequest(packet_loss_rate=1.0))

    # Idempotency disabled -> MUST NOT retry on timeout!
    cfg_no_idemp = TransportConfig(
        protocol="http",
        host=host,
        port=port,
        auth_token="test-token",
        timeout_ms=250,
        device_supports_idempotency=False,
        max_retries=3,
    )
    transport = HttpDeviceTransport(cfg_no_idemp)
    try:
        core.total_received = 0
        cmd = ServoCommand(channel=2, target_angle=110.0, movement_duration_ms=300)
        with pytest.raises(TransportError):
            await transport.send_command(cmd)
        # Exactly ONE transmission attempt occurred — zero blind retries!
        assert core.total_received == 1
    finally:
        core.update_faults(FaultUpdateRequest(reset_all=True))
        await transport.disconnect()


async def test_websocket_transport_real_socket_and_concurrent_commands(virtual_mcu_server) -> None:
    core, host, port = virtual_mcu_server
    cfg = TransportConfig(
        protocol="websocket",
        host=host,
        port=port,
        auth_token="test-token",
        timeout_ms=1500,
        device_supports_idempotency=True,
    )
    transport = WebSocketDeviceTransport(cfg)
    try:
        st = await transport.connect()
        assert st.connected is True
        assert st.protocol == "websocket"
        assert st.simulated is True

        cmds = [ServoCommand(channel=ch, target_angle=35.0 + ch * 12, movement_duration_ms=250) for ch in range(1, 9)]
        acks = await asyncio.gather(*(transport.send_command(c) for c in cmds))
        assert all(a.status == "completed" and a.simulated for a in acks)
        for ch in range(1, 9):
            assert core.channels[ch].current_angle == 35.0 + ch * 12

        assert await transport.send_emergency_stop("WS E-STOP") is True
        await asyncio.sleep(0.05)
        assert core.emergency_stopped is True
    finally:
        await transport.disconnect()


async def test_mqtt_transport_real_tcp_broker_and_virtual_mcu(local_mqtt_broker) -> None:
    _broker, mqtt_host, mqtt_port = local_mqtt_broker
    core = VirtualMicrocontrollerCore(
        device_id="mqtt-sim-mcu",
        auth_token="mqtt-secret",
        movement_latency_ms=5,
        supports_idempotency=True,
    )
    bridge = VirtualMcuMqttBridge(
        core,
        broker_host=mqtt_host,
        broker_port=mqtt_port,
        topic_prefix="livepulse/test-mcu",
    )
    await bridge.start()

    cfg = TransportConfig(
        protocol="mqtt",
        auth_token="mqtt-secret",
        timeout_ms=2000,
        device_supports_idempotency=True,
        mqtt_host=mqtt_host,
        mqtt_port=mqtt_port,
        mqtt_topic_prefix="livepulse/test-mcu",
        mqtt_qos=1,
    )
    transport = MqttDeviceTransport(cfg)
    try:
        st = await transport.connect()
        assert st.connected is True
        assert st.protocol == "mqtt"
        assert st.simulated is True
        assert st.device_id == "mqtt-sim-mcu"

        cmd = ServoCommand(channel=5, target_angle=145.0, movement_duration_ms=300)
        ack = await transport.send_command(cmd)
        assert ack.status == "completed"
        assert ack.acknowledged_angle == 145.0
        assert ack.simulated is True
        assert core.channels[5].current_angle == 145.0

        # Duplicate command over MQTT is deduplicated cleanly
        dup_ack = await transport.send_command(cmd)
        assert dup_ack.status == "duplicate"

        assert await transport.send_emergency_stop("MQTT E-STOP") is True
        await asyncio.sleep(0.1)
        assert core.emergency_stopped is True
    finally:
        await transport.disconnect()
        await bridge.stop()
