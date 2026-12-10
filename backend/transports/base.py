"""Abstract device transport contract, strict response parsing, and capability models."""

from __future__ import annotations

import abc
import time
from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError

from backend.models.config import TransportConfig
from backend.models.servo import CommandAck, ServoCommand

VALID_ACK_STATUSES = frozenset({"accepted", "completed", "duplicate", "rejected", "error"})


class TransportError(RuntimeError):
    """Raised when a transport fails to deliver or verify a command."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        code: str = "transport_error",
        outcome_unknown: bool = False,
        disconnected: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.code = code
        self.outcome_unknown = outcome_unknown
        self.disconnected = disconnected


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


def parse_heartbeat_status(
    data: Any,
    *,
    protocol: str,
    latency_ms: float,
    default_device_id: str,
) -> tuple[DeviceCapabilities, DeviceStatus]:
    """Strictly validate a device heartbeat payload, rejecting malformed/non-object responses."""
    if not isinstance(data, dict):
        raise TransportError(
            f"Microcontroller returned an invalid heartbeat response (expected JSON object, got {type(data).__name__}).",
            retryable=False,
            code="invalid_device_response",
        )
    caps_raw = data.get("capabilities", {})
    if caps_raw is None:
        caps_raw = {}
    if not isinstance(caps_raw, dict):
        raise TransportError(
            "Microcontroller heartbeat 'capabilities' field must be a JSON object.",
            retryable=False,
            code="invalid_device_response",
        )

    simulated = bool(data.get("simulated", caps_raw.get("simulated", False)))
    # Physical feedback can NEVER be true for a simulated device
    supports_physical = False if simulated else bool(caps_raw.get("supports_physical_feedback", False))

    try:
        channels = int(caps_raw.get("channels", 8))
        uptime = max(0.0, float(data.get("uptime_seconds", 0.0)))
    except (TypeError, ValueError) as exc:
        raise TransportError(
            f"Microcontroller heartbeat contained non-numeric telemetry fields: {exc}",
            retryable=False,
            code="invalid_device_response",
        ) from exc

    caps = DeviceCapabilities(
        supports_ack=bool(caps_raw.get("supports_ack", True)),
        supports_heartbeat=bool(caps_raw.get("supports_heartbeat", True)),
        supports_idempotency=bool(caps_raw.get("supports_idempotency", False)),
        supports_emergency_stop=bool(caps_raw.get("supports_emergency_stop", False)),
        supports_physical_feedback=supports_physical,
        channels=max(1, min(64, channels)),
        firmware_version=str(data.get("firmware_version", "unknown")),
        simulated=simulated,
    )
    status = DeviceStatus(
        connected=True,
        simulated=caps.simulated,
        device_id=str(data.get("device_id", default_device_id)),
        protocol=protocol,
        firmware_version=caps.firmware_version,
        emergency_stopped=bool(data.get("emergency_stopped", False)),
        uptime_seconds=uptime,
        last_heartbeat_at=time.time(),
        heartbeat_latency_ms=latency_ms,
        capabilities=caps,
        error=None,
    )
    return caps, status


def parse_command_ack(
    data: Any,
    *,
    command: ServoCommand,
    capabilities: DeviceCapabilities,
    elapsed_ms: float,
    http_success: bool = True,
) -> CommandAck:
    """Strictly validate a device CommandAck response and guard against false physical claims."""
    if not isinstance(data, dict):
        raise TransportError(
            f"Invalid device acknowledgement for command {command.command_id}: expected JSON object, got {type(data).__name__}.",
            retryable=False,
            code="invalid_device_response",
            outcome_unknown=True,
        )

    raw_status = data.get("status")
    if raw_status is None:
        raw_status = "accepted" if http_success else "rejected"
    if not isinstance(raw_status, str) or raw_status not in VALID_ACK_STATUSES:
        raise TransportError(
            f"Invalid device acknowledgement status {raw_status!r} for command {command.command_id}.",
            retryable=False,
            code="invalid_device_response",
            outcome_unknown=True,
        )

    raw_ch = data.get("channel", command.channel)
    try:
        ch_int = int(raw_ch)
    except (TypeError, ValueError) as exc:
        raise TransportError(
            f"Invalid channel {raw_ch!r} in device acknowledgement.",
            retryable=False,
            code="invalid_device_response",
            outcome_unknown=True,
        ) from exc

    ack_angle_raw = data.get("acknowledged_angle")
    ack_angle: Optional[float] = None
    if ack_angle_raw is not None:
        try:
            ack_angle = float(ack_angle_raw)
        except (TypeError, ValueError) as exc:
            raise TransportError(
                f"Invalid acknowledged_angle {ack_angle_raw!r} in device response.",
                retryable=False,
                code="invalid_device_response",
                outcome_unknown=True,
            ) from exc
        if not (0.0 <= ack_angle <= 180.0):
            raise TransportError(
                f"Device reported out-of-range acknowledged_angle ({ack_angle}) outside [0, 180].",
                retryable=False,
                code="invalid_device_response",
                outcome_unknown=True,
            )

    simulated = bool(data.get("simulated", capabilities.simulated))
    # Never trust physically_verified unless hardware explicitly declared physical sensor support AND is not simulated
    claimed_verified = bool(data.get("physically_verified", False))
    physically_verified = bool(
        claimed_verified and (not simulated) and capabilities.supports_physical_feedback
    )

    try:
        device_ts = float(data.get("device_timestamp", time.time()))
    except (TypeError, ValueError):
        device_ts = time.time()

    try:
        return CommandAck(
            command_id=str(data.get("command_id", command.command_id)),
            channel=ch_int,
            status=raw_status,  # type: ignore[arg-type]
            acknowledged_angle=ack_angle,
            physically_verified=physically_verified,
            simulated=simulated,
            device_timestamp=device_ts,
            latency_ms=elapsed_ms,
            message=str(data.get("message", "")),
            error_code=str(data["error_code"]) if data.get("error_code") is not None else None,
        )
    except ValidationError as exc:
        raise TransportError(
            f"Malformed device acknowledgement payload: {exc}",
            retryable=False,
            code="invalid_device_response",
            outcome_unknown=True,
        ) from exc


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
        self.duplicate_acks_ignored: int = 0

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
