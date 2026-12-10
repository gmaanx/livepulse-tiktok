"""Simulation Laboratory event generator for deterministic testing without live TikTok traffic."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Awaitable, Callable

from backend.models.events import NormalizedEvent, SourceMode
from backend.pipeline.normalizer import EventNormalizer

CATALOG_GIFTS: list[dict[str, Any]] = [
    {"gift_id": "5655", "gift_name": "Rose", "diamond_count": 1, "streakable": True},
    {"gift_id": "5487", "gift_name": "Finger Heart", "diamond_count": 5, "streakable": True},
    {"gift_id": "5827", "gift_name": "Ice Cream Cone", "diamond_count": 1, "streakable": True},
    {"gift_id": "7032", "gift_name": "Galaxy", "diamond_count": 1000, "streakable": False},
]


class SimulationEventGenerator:
    """Generates strictly tagged SourceMode.SIMULATION events for the Simulation Lab and benchmarks."""

    def __init__(
        self,
        normalizer: EventNormalizer,
        emit_fn: Callable[[NormalizedEvent], Awaitable[None]],
    ) -> None:
        self.normalizer = normalizer
        self._emit_fn = emit_fn

    async def emit_single_event(self, payload: dict[str, Any]) -> NormalizedEvent:
        ev = self.normalizer.normalize_dict(payload, source_mode=SourceMode.SIMULATION)
        if ev is None:
            raise ValueError(f"Invalid simulated event payload: {payload}")
        await self._emit_fn(ev)
        return ev

    async def emit_gift_streak(
        self,
        *,
        username: str = "sim_gifter",
        gift_id: str = "5487",
        gift_name: str = "Finger Heart",
        diamond_count: int = 5,
        total_repeats: int = 5,
        interval_ms: int = 120,
        include_duplicate: bool = False,
        include_out_of_order: bool = False,
        interrupt_without_end: bool = False,
    ) -> list[NormalizedEvent]:
        """Emit a realistic cumulative TikTok gift streak (1, 2, ..., N + repeat_end=True)."""
        streak_id = f"sim-streak-{uuid.uuid4().hex[:8]}"
        emitted: list[NormalizedEvent] = []

        for step in range(1, max(1, total_repeats) + 1):
            is_last = step == total_repeats
            ev = await self.emit_single_event(
                {
                    "event_type": "gift",
                    "user_id": username,
                    "username": username,
                    "gift_id": gift_id,
                    "gift_name": gift_name,
                    "diamond_count": diamond_count,
                    "repeat_count": step,
                    "streakable": True,
                    "repeat_end": False,
                    "streak_id": streak_id,
                }
            )
            emitted.append(ev)

            if include_duplicate and step == 2:
                # Re-emit exact duplicate packet with identical dedup_key
                dup = ev.model_copy(update={"received_at_monotonic": time.perf_counter()})
                await self._emit_fn(dup)
                emitted.append(dup)

            if include_out_of_order and step == 3:
                ooo = await self.emit_single_event(
                    {
                        "event_type": "gift",
                        "user_id": username,
                        "username": username,
                        "gift_id": gift_id,
                        "gift_name": gift_name,
                        "diamond_count": diamond_count,
                        "repeat_count": 2,
                        "streakable": True,
                        "repeat_end": False,
                        "streak_id": streak_id,
                        "dedup_key": f"ooo-{streak_id}-2",
                    }
                )
                emitted.append(ooo)

            if not is_last and interval_ms > 0:
                await asyncio.sleep(interval_ms / 1000.0)

        if not interrupt_without_end:
            if interval_ms > 0:
                await asyncio.sleep(min(interval_ms, 150) / 1000.0)
            # Terminal repeat_end=True packet with final cumulative repeat_count
            end_ev = await self.emit_single_event(
                {
                    "event_type": "gift",
                    "user_id": username,
                    "username": username,
                    "gift_id": gift_id,
                    "gift_name": gift_name,
                    "diamond_count": diamond_count,
                    "repeat_count": max(1, total_repeats),
                    "streakable": True,
                    "repeat_end": True,
                    "streak_id": streak_id,
                }
            )
            emitted.append(end_ev)
        return emitted

    async def emit_simultaneous_all_channels(self) -> list[NormalizedEvent]:
        """Fire concurrent events matching example rules across multiple servos simultaneously."""
        payloads = [
            {"event_type": "gift", "username": "sim_u1", "gift_id": "5655", "gift_name": "Rose", "repeat_count": 1, "streakable": True, "repeat_end": True, "streak_id": uuid.uuid4().hex[:8]},
            {"event_type": "gift", "username": "sim_u2", "gift_id": "5487", "gift_name": "Finger Heart", "repeat_count": 5, "streakable": True, "repeat_end": True, "streak_id": uuid.uuid4().hex[:8]},
            {"event_type": "gift", "username": "sim_u3", "gift_id": "5827", "gift_name": "Ice Cream Cone", "repeat_count": 2, "streakable": True, "repeat_end": True, "streak_id": uuid.uuid4().hex[:8]},
            {"event_type": "gift", "username": "sim_u4", "gift_id": "7032", "gift_name": "Galaxy", "repeat_count": 1, "streakable": False, "repeat_end": True},
            {"event_type": "like", "username": "sim_u5", "like_count": 25},
            {"event_type": "comment", "username": "sim_u6", "comment_text": "Go !pulse now!"},
            {"event_type": "follow", "username": "sim_u7"},
            {"event_type": "share", "username": "sim_u8"},
        ]
        results = await asyncio.gather(*(self.emit_single_event(p) for p in payloads))
        return list(results)

    async def emit_burst(
        self,
        *,
        count: int = 50,
        event_type: str = "gift",
        duplicate_ratio: float = 0.1,
    ) -> dict[str, int]:
        """Emit a high-rate burst of events to test non-blocking queueing and backpressure."""
        sent = 0
        duplicates_sent = 0
        last_ev: NormalizedEvent | None = None
        for idx in range(max(1, count)):
            if last_ev is not None and duplicate_ratio > 0 and idx % max(1, int(1 / duplicate_ratio)) == 0:
                dup = last_ev.model_copy(update={"received_at_monotonic": time.perf_counter()})
                await self._emit_fn(dup)
                duplicates_sent += 1
                sent += 1
                continue

            if event_type == "gift":
                gift = CATALOG_GIFTS[idx % len(CATALOG_GIFTS)]
                payload = {
                    "event_type": "gift",
                    "user_id": f"burst_user_{idx % 12}",
                    "username": f"burst_user_{idx % 12}",
                    "gift_id": gift["gift_id"],
                    "gift_name": gift["gift_name"],
                    "diamond_count": gift["diamond_count"],
                    "repeat_count": 5 if gift["gift_id"] == "5487" else 1,
                    "streakable": gift["streakable"],
                    "repeat_end": True,
                    "streak_id": f"burst-{idx}-{uuid.uuid4().hex[:6]}",
                }
            elif event_type == "like":
                payload = {"event_type": "like", "username": f"burst_u_{idx}", "like_count": 20}
            elif event_type == "comment":
                payload = {"event_type": "comment", "username": f"burst_u_{idx}", "comment_text": f"!pulse burst {idx}"}
            elif event_type in ("follow", "share"):
                payload = {"event_type": event_type, "username": f"burst_u_{idx}"}
            else:
                payload = {"event_type": "follow", "username": f"burst_u_{idx}"}

            last_ev = await self.emit_single_event(payload)
            sent += 1
        return {"events_sent": sent, "duplicates_injected": duplicates_sent}
