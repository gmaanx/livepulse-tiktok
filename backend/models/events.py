"""Event data models for TikTok LIVE and Simulation Laboratory sources."""

from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class EventType(str, Enum):
    GIFT = "gift"
    LIKE = "like"
    COMMENT = "comment"
    FOLLOW = "follow"
    SHARE = "share"
    CONNECT = "connect"
    DISCONNECT = "disconnect"
    LIVE_END = "live_end"


class SourceMode(str, Enum):
    LIVE = "live"
    SIMULATION = "simulation"


class GiftMetadata(BaseModel):
    gift_id: str = Field(..., min_length=1, description="Normalized string gift identifier")
    gift_name: str = Field(..., min_length=1, description="Human-readable gift name")
    normalized_name: str = Field(default="", description="Lowercase trimmed gift name for O(1) rule lookup")
    diamond_count: int = Field(default=0, ge=0)
    repeat_count: int = Field(default=1, ge=1, description="Cumulative repeat count from TikTok or simulator")
    repeat_end: bool = Field(default=True, description="True when streak ends or gift is non-streakable")
    streakable: bool = Field(default=False)
    streaking: bool = Field(default=False, description="True while streak is actively in progress")
    streak_id: Optional[str] = Field(default=None, description="Optional upstream group/combo identifier")

    def model_post_init(self, __context: Any) -> None:
        if not self.normalized_name:
            self.normalized_name = " ".join(self.gift_name.strip().lower().split())


class NormalizedEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    dedup_key: str = Field(..., min_length=1)
    event_type: EventType
    source_mode: SourceMode
    timestamp: float = Field(default_factory=time.time)
    received_at_monotonic: float = Field(default_factory=time.perf_counter)
    user_id: str = Field(default="anonymous")
    username: str = Field(default="anonymous")
    room_id: Optional[str] = None
    gift: Optional[GiftMetadata] = None
    like_count: int = Field(default=0, ge=0)
    comment_text: Optional[str] = None
    raw_seq: Optional[int] = None
    raw_summary: dict[str, Any] = Field(default_factory=dict)


class ProcessedEvent(BaseModel):
    """Output of deduplication and gift streak processing."""

    event: NormalizedEvent
    effective_quantity: int = Field(default=0, ge=0)
    streak_key: Optional[str] = None
    streak_total: int = Field(default=0, ge=0)
    streak_completed: bool = Field(default=False)
    streak_expired: bool = Field(default=False)
    is_duplicate: bool = Field(default=False)
    is_out_of_order: bool = Field(default=False)
    drop_reason: Optional[str] = None
    # Policies eligible to fire on this processed event
    eligible_policies: list[str] = Field(default_factory=list)
    # Previous total before this increment (for threshold crossing detection)
    previous_streak_total: int = Field(default=0, ge=0)
