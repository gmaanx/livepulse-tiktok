"""Application configuration models with conservative hardware safety defaults."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.errors import validate_host_value
from backend.models.rules import Rule, StreakPolicy
from backend.models.servo import QueuePolicy


class ServoChannelConfig(BaseModel):
    channel: int = Field(..., ge=1, le=8)
    label: str = Field(default="Servo")
    min_angle: float = Field(default=15.0, ge=0.0, le=180.0)
    max_angle: float = Field(default=165.0, ge=0.0, le=180.0)
    safe_angle: float = Field(default=90.0, ge=0.0, le=180.0)
    cooldown_ms: int = Field(default=500, ge=0, le=300000)
    max_queue_size: int = Field(default=16, ge=1, le=256)
    queue_policy: QueuePolicy = Field(default=QueuePolicy.FIFO)
    estimated_current_ma: int = Field(default=300, ge=50, le=5000)

    @model_validator(mode="after")
    def validate_angles(self) -> "ServoChannelConfig":
        if self.min_angle >= self.max_angle:
            raise ValueError(
                f"Channel {self.channel}: min_angle ({self.min_angle}) must be less than max_angle ({self.max_angle})"
            )
        if not (self.min_angle <= self.safe_angle <= self.max_angle):
            raise ValueError(
                f"Channel {self.channel}: safe_angle ({self.safe_angle}) must be within [{self.min_angle}, {self.max_angle}]"
            )
        return self


class SafetyConfig(BaseModel):
    """Conservative default hardware safety limits until client confirms physical specs."""

    global_min_angle: float = Field(default=15.0, ge=0.0, le=180.0)
    global_max_angle: float = Field(default=165.0, ge=0.0, le=180.0)
    min_movement_duration_ms: int = Field(default=150, ge=50, le=10000)
    max_movement_duration_ms: int = Field(default=5000, ge=100, le=60000)
    max_commands_per_second_per_servo: float = Field(default=4.0, gt=0.1, le=50.0)
    max_commands_per_second_global: float = Field(default=20.0, gt=0.5, le=200.0)
    default_cooldown_ms: int = Field(default=500, ge=0, le=300000)
    command_ttl_ms: int = Field(default=3000, ge=200, le=60000)
    max_simultaneous_moving_servos: int = Field(
        default=2,
        ge=1,
        le=8,
        description="Conservative default: limit concurrent moving servos until power supply is verified.",
    )
    power_budget_enabled: bool = Field(default=True)
    max_power_budget_ma: int = Field(default=1200, ge=200, le=20000)
    move_to_safe_on_reset: bool = Field(default=True)
    clear_queues_on_disconnect: bool = Field(default=True)
    allow_stale_replay_on_reconnect: bool = Field(
        default=False,
        description="Safety invariant: must remain False to prevent replaying stale movement commands.",
    )

    @model_validator(mode="after")
    def validate_safety(self) -> "SafetyConfig":
        if self.global_min_angle >= self.global_max_angle:
            raise ValueError("global_min_angle must be less than global_max_angle")
        if self.min_movement_duration_ms > self.max_movement_duration_ms:
            raise ValueError("min_movement_duration_ms cannot exceed max_movement_duration_ms")
        if self.allow_stale_replay_on_reconnect:
            raise ValueError("allow_stale_replay_on_reconnect must remain False for hardware safety")
        return self


class StreakConfig(BaseModel):
    expiration_seconds: float = Field(default=5.0, ge=0.5, le=120.0)
    dedup_ttl_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    dedup_max_entries: int = Field(default=20000, ge=100, le=500000)
    default_policy: StreakPolicy = Field(default=StreakPolicy.ON_COMPLETE)
    flush_on_disconnect: bool = Field(default=False)


class TransportConfig(BaseModel):
    protocol: Literal["http", "websocket", "mqtt"] = "http"
    host: str = Field(default="127.0.0.1", min_length=1)
    port: int = Field(default=9001, ge=1, le=65535)
    auth_token: str = Field(default="livepulse-local-dev-token")
    timeout_ms: int = Field(default=2000, ge=100, le=30000)
    heartbeat_interval_ms: int = Field(default=3000, ge=500, le=60000)
    device_supports_idempotency: bool = Field(
        default=False,
        description="Only enable automatic movement retries when device firmware guarantees command_id deduplication.",
    )
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_ms: int = Field(default=250, ge=50, le=10000)
    mqtt_host: str = Field(default="127.0.0.1", min_length=1)
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    mqtt_username: str = Field(default="")
    mqtt_password: str = Field(default="")
    mqtt_topic_prefix: str = Field(default="livepulse/mcu-01", min_length=1)
    mqtt_qos: int = Field(default=1, ge=0, le=1)

    @field_validator("host")
    @classmethod
    def check_host(cls, v: str) -> str:
        return validate_host_value(v, "transport.host")

    @field_validator("mqtt_host")
    @classmethod
    def check_mqtt_host(cls, v: str) -> str:
        return validate_host_value(v, "transport.mqtt_host")

    @field_validator("mqtt_topic_prefix")
    @classmethod
    def check_topic_prefix(cls, v: str) -> str:
        cleaned = v.strip().strip("/")
        if not cleaned or "#" in cleaned or "+" in cleaned or any(c.isspace() for c in cleaned):
            raise ValueError("mqtt_topic_prefix cannot be empty or contain MQTT wildcards (+, #) or spaces.")
        return cleaned


class TikTokConfig(BaseModel):
    username: str = Field(default="")
    auto_connect: bool = Field(default=False)
    reconnect_base_delay_s: float = Field(default=2.0, ge=0.5, le=60.0)
    reconnect_max_delay_s: float = Field(default=60.0, ge=2.0, le=600.0)
    reconnect_max_attempts: int = Field(default=0, ge=0, le=1000)
    sign_api_key: str = Field(default="")
    fetch_room_info_timeout_s: float = Field(default=10.0, ge=2.0, le=60.0)


def default_servo_configs() -> list[ServoChannelConfig]:
    return [
        ServoChannelConfig(channel=ch, label=f"Servo {ch}")
        for ch in range(1, 9)
    ]


class AppConfig(BaseModel):
    config_notice: str = Field(
        default="Conservative default configuration. Verify physical servo limits before connecting hardware."
    )
    tiktok: TikTokConfig = Field(default_factory=TikTokConfig)
    transport: TransportConfig = Field(default_factory=TransportConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    streak: StreakConfig = Field(default_factory=StreakConfig)
    servos: list[ServoChannelConfig] = Field(default_factory=default_servo_configs)
    rules: list[Rule] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_servos_and_bounds(self) -> "AppConfig":
        channels = [s.channel for s in self.servos]
        if sorted(channels) != list(range(1, 9)):
            raise ValueError("Configuration must define exactly eight servo channels numbered 1 through 8")
        # Ensure channel limits do not violate global safety bounds
        for servo in self.servos:
            if servo.min_angle < self.safety.global_min_angle:
                raise ValueError(
                    f"Channel {servo.channel} min_angle ({servo.min_angle}) is below global_min_angle ({self.safety.global_min_angle})"
                )
            if servo.max_angle > self.safety.global_max_angle:
                raise ValueError(
                    f"Channel {servo.channel} max_angle ({servo.max_angle}) exceeds global_max_angle ({self.safety.global_max_angle})"
                )
        return self

    def servo_map(self) -> dict[int, ServoChannelConfig]:
        return {s.channel: s for s in self.servos}
