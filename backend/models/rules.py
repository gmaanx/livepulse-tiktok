"""Rule engine models for mapping TikTok LIVE interactions to 8 servo channels."""

from __future__ import annotations

import uuid
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, model_validator

from backend.models.events import EventType


class StreakPolicy(str, Enum):
    ON_COMPLETE = "on_complete"
    ON_INCREMENT = "on_increment"
    ON_THRESHOLD = "on_threshold"


class ServoActionSpec(BaseModel):
    """One servo movement step within a single-servo or multi-servo rule."""

    channel: int = Field(..., ge=1, le=8)
    target_angle: float = Field(..., ge=0.0, le=180.0)
    movement_duration_ms: int = Field(default=400, ge=50, le=30000)
    hold_duration_ms: int = Field(default=0, ge=0, le=60000)
    return_angle: Optional[float] = Field(default=None, ge=0.0, le=180.0)
    delay_ms: int = Field(default=0, ge=0, le=10000)


class Rule(BaseModel):
    """Configurable event-to-servo automation rule."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    is_example: bool = Field(default=False)
    enabled: bool = Field(default=True)
    event_type: EventType
    gift_id: Optional[str] = Field(default=None)
    gift_name: Optional[str] = Field(default=None)
    comment_contains: Optional[str] = Field(default=None)
    quantity_threshold: int = Field(default=1, ge=1)
    streak_policy: StreakPolicy = Field(default=StreakPolicy.ON_COMPLETE)
    target_channel: int = Field(default=1, ge=1, le=8)
    target_angle: float = Field(default=90.0, ge=0.0, le=180.0)
    movement_duration_ms: int = Field(default=400, ge=50, le=30000)
    hold_duration_ms: int = Field(default=500, ge=0, le=60000)
    return_angle: Optional[float] = Field(default=90.0, ge=0.0, le=180.0)
    actions: list[ServoActionSpec] = Field(default_factory=list)
    cooldown_ms: int = Field(default=500, ge=0, le=300000)
    priority: int = Field(default=100, ge=0, le=10000)

    @model_validator(mode="after")
    def normalize_fields(self) -> "Rule":
        if self.gift_id is not None:
            cleaned = self.gift_id.strip()
            self.gift_id = cleaned if cleaned else None
        if self.gift_name is not None:
            cleaned = " ".join(self.gift_name.strip().split())
            self.gift_name = cleaned if cleaned else None
        if self.comment_contains is not None:
            cleaned = self.comment_contains.strip()
            self.comment_contains = cleaned if cleaned else None
        return self

    def resolved_actions(self) -> list[ServoActionSpec]:
        """Return multi-servo actions if configured, else a single action from primary fields."""
        if self.actions:
            return list(self.actions)
        return [
            ServoActionSpec(
                channel=self.target_channel,
                target_angle=self.target_angle,
                movement_duration_ms=self.movement_duration_ms,
                hold_duration_ms=self.hold_duration_ms,
                return_angle=self.return_angle,
                delay_ms=0,
            )
        ]


class RuleValidationResult(BaseModel):
    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RuleEvaluationResult(BaseModel):
    matched_rules: list[Rule] = Field(default_factory=list)
    actions_planned: list[tuple[str, str, ServoActionSpec]] = Field(default_factory=list)
    evaluation_latency_ms: float = 0.0
    skipped_reasons: dict[str, str] = Field(default_factory=dict)
