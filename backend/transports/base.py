"""Abstract device transport contract and capability models."""

from __future__ import annotations

import abc
import time
from typing import Optional

from pydantic import BaseModel, Field

from backend.models.config import TransportConfig
from backend.models.servo import CommandAck, ServoCommand


class TransportError(RuntimeError):
    """Raised when a transport fails to deliver or verify a command."""

    def __init__(self, message: str, *, retryable: bool = False, code: str = "transport_error") -> None:
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class DeviceCapabilities(BaseModel):
    supports_ack: bool = True
    supports_heartbeat: bool = True
    supports_idempotency: bool = False
    supports_emergency_stop: bool = False
    supports_physical_feedback: bool = False
    channels: int = 8
    firmware_version: str = "unknown"
    simulated: bool = False


class DeviceStatus(BaseModel):
    connected: bool = False
    simulated: bool = False
    device_id: str = "unknown"
    protocol: str = "http"
    firmware_version: str = "unknown"
    emergency_stopped: bool = False
    uptime_seconds: float = 0.0
    last_heartbeat_at: Optional[float] = None
    heartbeat_latency_ms: Optional[float] = None
    capabilities: DeviceCapabilities = Field(default_factory=DeviceCapabilities)
    error: Optional[str] = None


class DeviceTransport(abc.ABC):
    """Pluggable abstraction for local microcontroller communication."""

    protocol_name: str = "unknown"

    def __init__(self, config: TransportConfig) -> None:
        self.config = config
        self._connected: bool = False
        self._capabilities = DeviceCapabilities(
            supports_idempotency=config.device_supports_idempotency
        )
        self._last_status = DeviceStatus(
            connected=False,
            protocol=self.protocol_name,
            capabilities=self._capabilities,
        )

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def capabilities(self) -> DeviceCapabilities:
        return self._capabilities

    @property
    def is_simulated_device(self) -> bool:
        return self._capabilities.simulated

    @property
    def last_status(self) -> DeviceStatus:
        return self._last_status

    def can_safely_retry(self, attempt: int, command: ServoCommand) -> bool:
        """
        Safety rule: NEVER blindly retry a movement command when execution status is unknown.
        Retries are strictly gated on verified device-side command_id idempotency.
        """
        if not self.config.device_supports_idempotency:
            return False
        if not self._capabilities.supports_idempotency:
            return False
        if attempt >= self.config.max_retries:
            return False
        if command.is_expired(time.time()):
            return False
        return True

    @abc.abstractmethod
    async def connect(self) -> DeviceStatus:
        """Establish connection / verify reachability and query device capabilities."""

    @abc.abstractmethod
    async def disconnect(self) -> None:
        """Close active network sockets and release pooled connections."""

    @abc.abstractmethod
    async def send_command(self, command: ServoCommand) -> CommandAck:
        """Transmit a ServoCommand to the device and return its CommandAck."""

    @abc.abstractmethod
    async def send_emergency_stop(self, reason: str = "Emergency stop") -> bool:
        """Attempt to signal emergency stop to the microcontroller if supported."""

    @abc.abstractmethod
    async def heartbeat(self) -> DeviceStatus:
        """Perform a health check / heartbeat against the device."""
