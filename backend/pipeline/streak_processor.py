"""TTL deduplication and cumulative TikTok gift streak processor."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional

from backend.models.config import StreakConfig
from backend.models.events import EventType, NormalizedEvent, ProcessedEvent
from backend.models.rules import StreakPolicy

logger = logging.getLogger("livepulse.streak")


class DeduplicationCache:
    """Bounded OrderedDict TTL cache for O(1) duplicate detection."""

    def __init__(self, ttl_seconds: float = 60.0, max_entries: int = 20000) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: OrderedDict[str, float] = OrderedDict()

    def update_limits(self, ttl_seconds: float, max_entries: int) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._prune(time.monotonic())

    def seen_or_add(self, key: str, now: Optional[float] = None) -> bool:
        """Return True if key is a live duplicate; otherwise record it and return False."""
        ts = time.monotonic() if now is None else now
        self._prune(ts)
        if key in self._entries:
            return True
        self._entries[key] = ts + self.ttl_seconds
        if len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
        return False

    def contains(self, key: str, now: Optional[float] = None) -> bool:
        ts = time.monotonic() if now is None else now
        exp = self._entries.get(key)
        if exp is None:
            return False
        if exp <= ts:
            del self._entries[key]
            return False
        return True

    def _prune(self, now: float) -> None:
        while self._entries:
            oldest_key, expiry = next(iter(self._entries.items()))
            if expiry <= now:
                self._entries.popitem(last=False)
            else:
                break

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


@dataclass
class ActiveStreak:
    streak_key: str
    user_id: str
    gift_id: str
    streak_id: Optional[str]
    max_repeat_seen: int
    last_event: NormalizedEvent
    started_at: float
    last_updated_at: float
    completed: bool = False
    triggered_threshold_rules: set[str] = field(default_factory=set)


@dataclass
class CompletedStreakTombstone:
    streak_key: str
    streak_id: Optional[str]
    final_repeat_count: int
    completed_at: float


class GiftStreakProcessor:
    """
    Stateful deduplication and gift streak tracker.

    Guarantees:
    - Never double-counts TikTok cumulative repeat_count values as independent gifts.
    - Tracks overlapping streaks independently per (user_id, gift_id, streak_id).
    - Computes exact incremental deltas even if intermediate packets are skipped.
    - Detects and drops duplicate events and late out-of-order streak packets.
    - Supports three execution policies: on_complete, on_increment, on_threshold.
    - Safely handles streak expiration and connection interruptions/reconnections.
    """

    def __init__(self, config: Optional[StreakConfig] = None, max_active_streaks: int = 5000) -> None:
        self.config = config or StreakConfig()
        self.max_active_streaks = max_active_streaks
        self.dedup_cache = DeduplicationCache(
            ttl_seconds=self.config.dedup_ttl_seconds,
            max_entries=self.config.dedup_max_entries,
        )
        self._active_streaks: OrderedDict[str, ActiveStreak] = OrderedDict()
        self._completed_tombstones: OrderedDict[str, CompletedStreakTombstone] = OrderedDict()
        # Tracks which (streak_key, rule_id) pairs already triggered on_threshold
        self._threshold_fired: OrderedDict[str, set[str]] = OrderedDict()

    def update_config(self, config: StreakConfig) -> None:
        self.config = config
        self.dedup_cache.update_limits(config.dedup_ttl_seconds, config.dedup_max_entries)

    def _make_streak_key(self, event: NormalizedEvent) -> str:
        assert event.gift is not None
        sid = event.gift.streak_id or "default"
        return f"{event.user_id}:{event.gift.gift_id}:{sid}"

    def _prune_tombstones(self, now: float) -> None:
        ttl = max(self.config.expiration_seconds * 3.0, self.config.dedup_ttl_seconds)
        while self._completed_tombstones:
            k, tomb = next(iter(self._completed_tombstones.items()))
            if (now - tomb.completed_at) > ttl:
                self._completed_tombstones.popitem(last=False)
                self._threshold_fired.pop(k, None)
            else:
                break

    def process(self, event: NormalizedEvent, *, now: Optional[float] = None) -> ProcessedEvent:
        """Process a single normalized event and compute effective quantities and eligible policies."""
        ts = time.monotonic() if now is None else now
        self._prune_tombstones(ts)

        # 1. Exact duplicate suppression via bounded TTL cache
        if self.dedup_cache.seen_or_add(event.dedup_key, now=ts):
            return ProcessedEvent(
                event=event,
                effective_quantity=0,
                is_duplicate=True,
                drop_reason="duplicate_event_key",
            )

        # Non-gift events pass straight through after dedup
        if event.event_type != EventType.GIFT:
            qty = event.like_count if event.event_type == EventType.LIKE else 1
            if event.event_type in (EventType.CONNECT, EventType.DISCONNECT, EventType.LIVE_END):
                qty = 0
            return ProcessedEvent(
                event=event,
                effective_quantity=qty,
                streak_total=qty,
                streak_completed=True,
                eligible_policies=[
                    StreakPolicy.ON_COMPLETE.value,
                    StreakPolicy.ON_INCREMENT.value,
                    StreakPolicy.ON_THRESHOLD.value,
                ],
            )

        if event.gift is None:
            return ProcessedEvent(
                event=event,
                effective_quantity=0,
                drop_reason="missing_gift_metadata",
            )

        gift = event.gift

        # 2. Non-streakable gifts complete immediately as single atomic grants
        if not gift.streakable and gift.repeat_end:
            unique_key = f"{event.user_id}:{gift.gift_id}:{event.event_id}"
            return ProcessedEvent(
                event=event,
                effective_quantity=gift.repeat_count,
                streak_key=unique_key,
                streak_total=gift.repeat_count,
                previous_streak_total=0,
                streak_completed=True,
                eligible_policies=[
                    StreakPolicy.ON_COMPLETE.value,
                    StreakPolicy.ON_INCREMENT.value,
                    StreakPolicy.ON_THRESHOLD.value,
                ],
            )

        # 3. Streakable gift processing
        streak_key = self._make_streak_key(event)
        active = self._active_streaks.get(streak_key)

        # Check if an expired active streak sits under the same key -> finalize before starting anew
        if active is not None and (ts - active.last_updated_at) > self.config.expiration_seconds:
            self._finalize_streak(active, ts)
            active = None

        # Check tombstones for duplicate/out-of-order late packets belonging to an already-finished streak
        tomb = self._completed_tombstones.get(streak_key)
        if active is None and tomb is not None:
            if gift.streak_id is not None:
                # Same explicit streak_id already completed -> any subsequent packet is duplicate or out-of-order
                is_ooo = gift.repeat_count < tomb.final_repeat_count or not gift.repeat_end
                return ProcessedEvent(
                    event=event,
                    effective_quantity=0,
                    streak_key=streak_key,
                    streak_total=tomb.final_repeat_count,
                    is_duplicate=not is_ooo,
                    is_out_of_order=is_ooo,
                    drop_reason="late_packet_for_completed_streak",
                )
            # Without an explicit streak_id: if repeat_count > 1 and <= final count within grace window,
            # this is a delayed out-of-order packet from the just-completed streak, not a fresh streak starting at 1.
            grace = self.config.expiration_seconds
            if (
                (ts - tomb.completed_at) <= grace
                and gift.repeat_count > 1
                and gift.repeat_count <= tomb.final_repeat_count
                and not gift.repeat_end
            ):
                return ProcessedEvent(
                    event=event,
                    effective_quantity=0,
                    streak_key=streak_key,
                    streak_total=tomb.final_repeat_count,
                    is_out_of_order=True,
                    drop_reason="out_of_order_after_completion",
                )
            # Otherwise a fresh streak without streak_id is starting (e.g., repeat_count == 1)
            del self._completed_tombstones[streak_key]
            self._threshold_fired.pop(streak_key, None)

        if active is None:
            if len(self._active_streaks) >= self.max_active_streaks:
                oldest_key, oldest_st = self._active_streaks.popitem(last=False)
                self._finalize_streak(oldest_st, ts)
            active = ActiveStreak(
                streak_key=streak_key,
                user_id=event.user_id,
                gift_id=gift.gift_id,
                streak_id=gift.streak_id,
                max_repeat_seen=0,
                last_event=event,
                started_at=ts,
                last_updated_at=ts,
            )
            self._active_streaks[streak_key] = active
            self._threshold_fired.setdefault(streak_key, set())
            if len(self._threshold_fired) > 10000:
                self._threshold_fired.popitem(last=False)

        prev_total = active.max_repeat_seen

        # Out-of-order packet: repeat_count decreased below already confirmed high-water mark
        if gift.repeat_count < prev_total:
            return ProcessedEvent(
                event=event,
                effective_quantity=0,
                streak_key=streak_key,
                streak_total=prev_total,
                previous_streak_total=prev_total,
                is_out_of_order=True,
                drop_reason="out_of_order_repeat_count",
            )

        # Duplicate mid-streak repeat_count (e.g. repeat_count=3 arriving twice while still streaking)
        if gift.repeat_count == prev_total and not gift.repeat_end:
            return ProcessedEvent(
                event=event,
                effective_quantity=0,
                streak_key=streak_key,
                streak_total=prev_total,
                previous_streak_total=prev_total,
                is_duplicate=True,
                drop_reason="duplicate_streak_repeat_count",
            )

        delta = gift.repeat_count - prev_total
        active.max_repeat_seen = gift.repeat_count
        active.last_event = event
        active.last_updated_at = ts

        eligible: list[str] = []
        if delta > 0:
            eligible.append(StreakPolicy.ON_INCREMENT.value)
            eligible.append(StreakPolicy.ON_THRESHOLD.value)

        completed = bool(gift.repeat_end)
        if completed:
            eligible.append(StreakPolicy.ON_COMPLETE.value)
            # If threshold wasn't checked yet (e.g., repeat_count=5 arrived directly with repeat_end=True)
            if StreakPolicy.ON_THRESHOLD.value not in eligible:
                eligible.append(StreakPolicy.ON_THRESHOLD.value)
            self._finalize_streak(active, ts)

        return ProcessedEvent(
            event=event,
            effective_quantity=delta,
            streak_key=streak_key,
            streak_total=active.max_repeat_seen,
            previous_streak_total=prev_total,
            streak_completed=completed,
            eligible_policies=eligible,
        )

    def _finalize_streak(self, active: ActiveStreak, now: float) -> None:
        active.completed = True
        self._active_streaks.pop(active.streak_key, None)
        self._completed_tombstones[active.streak_key] = CompletedStreakTombstone(
            streak_key=active.streak_key,
            streak_id=active.streak_id,
            final_repeat_count=active.max_repeat_seen,
            completed_at=now,
        )
        if len(self._completed_tombstones) > 5000:
            old_key, _ = self._completed_tombstones.popitem(last=False)
            self._threshold_fired.pop(old_key, None)

    def expire_stale_streaks(self, now: Optional[float] = None) -> list[ProcessedEvent]:
        """Expire streaks silent past expiration_seconds and emit one completion event per expired streak."""
        ts = time.monotonic() if now is None else now
        expired_events: list[ProcessedEvent] = []
        expired_keys = [
            key
            for key, st in self._active_streaks.items()
            if (ts - st.last_updated_at) >= self.config.expiration_seconds
        ]
        for key in expired_keys:
            st = self._active_streaks.get(key)
            if st is None:
                continue
            self._finalize_streak(st, ts)
            expired_events.append(
                ProcessedEvent(
                    event=st.last_event,
                    effective_quantity=0,  # increments already emitted; only on_complete fires now
                    streak_key=st.streak_key,
                    streak_total=st.max_repeat_seen,
                    previous_streak_total=st.max_repeat_seen,
                    streak_completed=True,
                    streak_expired=True,
                    eligible_policies=[StreakPolicy.ON_COMPLETE.value],
                )
            )
        return expired_events

    def handle_connection_interruption(self, now: Optional[float] = None) -> list[ProcessedEvent]:
        """
        Safe handling on TikTok disconnect/reconnect.

        Moves active streaks to tombstones so post-reconnect replays of old streak_ids
        never double-trigger. Only emits completion events if flush_on_disconnect is True.
        """
        ts = time.monotonic() if now is None else now
        flushed: list[ProcessedEvent] = []
        for key in list(self._active_streaks.keys()):
            st = self._active_streaks[key]
            self._finalize_streak(st, ts)
            if self.config.flush_on_disconnect and st.max_repeat_seen > 0:
                flushed.append(
                    ProcessedEvent(
                        event=st.last_event,
                        effective_quantity=0,
                        streak_key=st.streak_key,
                        streak_total=st.max_repeat_seen,
                        previous_streak_total=st.max_repeat_seen,
                        streak_completed=True,
                        streak_expired=True,
                        eligible_policies=[StreakPolicy.ON_COMPLETE.value],
                    )
                )
        return flushed

    def mark_threshold_fired(self, streak_key: Optional[str], rule_id: str) -> bool:
        """
        Latch a rule's on_threshold trigger for a given streak.
        Returns True if this is the first time firing (allowed), False if already fired.
        """
        if not streak_key:
            return True
        fired = self._threshold_fired.setdefault(streak_key, set())
        if rule_id in fired:
            return False
        fired.add(rule_id)
        return True

    def active_streak_count(self) -> int:
        return len(self._active_streaks)

    def reset(self) -> None:
        self.dedup_cache.clear()
        self._active_streaks.clear()
        self._completed_tombstones.clear()
        self._threshold_fired.clear()
