"""Dependency-injection factory for microcontroller network transports."""

from __future__ import annotations

from backend.models.config import TransportConfig
from backend.transports.base import DeviceTransport
from backend.transports.http_transport import HttpDeviceTransport
from backend.transports.mqtt_transport import MqttDeviceTransport
from backend.transports.ws_transport import WebSocketDeviceTransport


def create_transport(config: TransportConfig) -> DeviceTransport:
    protocol = config.protocol.lower()
    if protocol == "http":
        return HttpDeviceTransport(config)
    if protocol == "websocket":
        return WebSocketDeviceTransport(config)
    if protocol == "mqtt":
        return MqttDeviceTransport(config)
    raise ValueError(f"Unsupported transport protocol: {config.protocol!r}")
