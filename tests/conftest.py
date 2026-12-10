"""Shared pytest fixtures spinning up real local TCP Virtual MCU and MQTT broker instances."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from typing import AsyncGenerator

import pytest
import uvicorn

from simulator.mqtt_test_broker import LocalMqttBroker
from simulator.virtual_mcu import VirtualMicrocontrollerCore, create_virtual_mcu_app


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class LiveUvicornServer:
    """Runs an ASGI app on a real localhost TCP port in a background thread for genuine network tests."""

    def __init__(self, app, host: str = "127.0.0.1", port: int | None = None) -> None:
        self.host = host
        self.port = port or get_free_port()
        self.config = uvicorn.Config(app, host=self.host, port=self.port, log_level="warning")
        self.server = uvicorn.Server(self.config)
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 8.0
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        if not self.server.started:
            raise RuntimeError(f"Uvicorn server on {self.host}:{self.port} failed to start")

    def stop(self) -> None:
        self.server.should_exit = True
        if self._thread:
            self._thread.join(timeout=5.0)


@pytest.fixture
async def virtual_mcu_server() -> AsyncGenerator[tuple[VirtualMicrocontrollerCore, str, int], None]:
    core = VirtualMicrocontrollerCore(
        device_id="test-virtual-mcu",
        auth_token="test-token",
        movement_latency_ms=5,
        supports_idempotency=True,
    )
    app = create_virtual_mcu_app(core)
    srv = LiveUvicornServer(app)
    srv.start()
    try:
        yield core, srv.host, srv.port
    finally:
        srv.stop()


@pytest.fixture
async def local_mqtt_broker() -> AsyncGenerator[tuple[LocalMqttBroker, str, int], None]:
    broker = LocalMqttBroker(host="127.0.0.1", port=0)
    port = await broker.start()
    try:
        yield broker, "127.0.0.1", port
    finally:
        await broker.stop()
