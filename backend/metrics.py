"""Real-time performance telemetry, latency percentiles, and closed-form command accounting."""

from __future__ import annotations

import math
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import psutil


@dataclass
class RollingLatencyStats:
    """Fixed-capacity ring buffer for computing p50/p95/p99 latency in milliseconds."""

    max_samples: int = 4096
    samples: deque[float] = field(default_factory=lambda: deque(maxlen=4096))
    count: int = 0
    total_ms: float = 0.0
    max_ms: float = 0.0

    def __post_init__(self) -> None:
        if self.samples.maxlen != self.max_samples:
            self.samples = deque(self.samples, maxlen=self.max_samples)

    def record(self, value_ms: float) -> None:
        val = max(0.0, float(value_ms))
        self.samples.append(val)
        self.count += 1
        self.total_ms += val
        if val > self.max_ms:
            self.max_ms = val

    def summary(self) -> dict[str, float | int]:
        if not self.samples:
            return {
                "count": self.count,
                "p50_ms": 0.0,
                "p95_ms": 0.0,
                "p99_ms": 0.0,
                "avg_ms": 0.0,
                "max_ms": round(self.max_ms, 3),
            }
        ordered = sorted(self.samples)
        n = len(ordered)

        def pct(p: float) -> float:
            idx = max(0, min(n - 1, math.ceil((p / 100.0) * n) - 1))
            return round(ordered[idx], 3)

        return {
            "count": self.count,
            "p50_ms": pct(50),
            "p95_ms": pct(95),
            "p99_ms": pct(99),
            "avg_ms": round(sum(ordered) / n, 3),
            "max_ms": round(self.max_ms, 3),
        }

    def reset(self) -> None:
        self.samples.clear()
        self.count = 0
        self.total_ms = 0.0
        self.max_ms = 0.0


class MetricsCollector:
    """
    Tracks pipeline counters, closed-form command lifecycle outcomes, stage latencies,
    queue depths, and process resources.

    Command Accounting Invariant:
        commands_created == (
            commands_acknowledged
            + commands_rejected_safety
            + commands_dropped_queue
            + commands_replaced
            + commands_coalesced
            + commands_expired
            + commands_failed
            + commands_cancelled
            + commands_execution_unknown
            + commands_in_flight
            + current_queue_depth
        )
    """

    def __init__(self, max_samples: int = 4096) -> None:
        self.started_at = time.time()
        self._process = psutil.Process(os.getpid())
        try:
            self._process.cpu_percent(interval=None)
        except Exception:
            pass

        self.events_received: int = 0
        self.events_deduplicated: int = 0
        self.events_matched: int = 0
        self.events_unmatched: int = 0
        self.events_dropped: int = 0

        # Complete mutually-exclusive command lifecycle counters
        self.commands_created: int = 0
        self.commands_dispatched: int = 0
        self.commands_acknowledged: int = 0
        self.commands_rejected_safety: int = 0
        self.commands_dropped_queue: int = 0
        self.commands_replaced: int = 0
        self.commands_coalesced: int = 0
        self.commands_expired: int = 0
        self.commands_failed: int = 0
        self.commands_cancelled: int = 0
        self.commands_execution_unknown: int = 0
        self.commands_in_flight: int = 0
        self.duplicate_acks_ignored: int = 0
        self.peak_queue_depth: int = 0

        self.normalization_ms = RollingLatencyStats(max_samples=max_samples)
        self.rule_eval_ms = RollingLatencyStats(max_samples=max_samples)
        self.queue_wait_ms = RollingLatencyStats(max_samples=max_samples)
        self.dispatch_ms = RollingLatencyStats(max_samples=max_samples)
        self.ack_ms = RollingLatencyStats(max_samples=max_samples)
        self.e2e_ms = RollingLatencyStats(max_samples=max_samples)

        self._last_resource_sample_ts = 0.0
        self._cached_cpu_pct = 0.0
        self._cached_rss_mb = 0.0

    @property
    def commands_rejected(self) -> int:
        """Backward-compatible aggregate of safety rejections + queue policy drops."""
        return self.commands_rejected_safety + self.commands_dropped_queue

    def observe_queue_depth(self, total_depth: int) -> None:
        if total_depth > self.peak_queue_depth:
            self.peak_queue_depth = total_depth

    def sample_resources(self, force: bool = False) -> tuple[float, float]:
        now = time.monotonic()
        if force or (now - self._last_resource_sample_ts) >= 0.5:
            try:
                self._cached_cpu_pct = round(self._process.cpu_percent(interval=None), 2)
                self._cached_rss_mb = round(self._process.memory_info().rss / (1024 * 1024), 2)
            except Exception:
                pass
            self._last_resource_sample_ts = now
        return self._cached_cpu_pct, self._cached_rss_mb

    def reconciliation(self, current_queue_depth: int = 0, scheduled_delayed: int = 0) -> dict[str, Any]:
        terminal_total = (
            self.commands_acknowledged
            + self.commands_rejected_safety
            + self.commands_dropped_queue
            + self.commands_replaced
            + self.commands_coalesced
            + self.commands_expired
            + self.commands_failed
            + self.commands_cancelled
            + self.commands_execution_unknown
        )
        active_total = current_queue_depth + self.commands_in_flight + scheduled_delayed
        accounted = terminal_total + active_total
        unaccounted = self.commands_created - accounted
        return {
            "created": self.commands_created,
            "terminal_total": terminal_total,
            "active_total": active_total,
            "accounted": accounted,
            "unaccounted": unaccounted,
            "reconciled": unaccounted == 0,
            "breakdown": {
                "acknowledged": self.commands_acknowledged,
                "rejected_safety": self.commands_rejected_safety,
                "dropped_queue": self.commands_dropped_queue,
                "replaced": self.commands_replaced,
                "coalesced": self.commands_coalesced,
                "expired": self.commands_expired,
                "failed": self.commands_failed,
                "cancelled": self.commands_cancelled,
                "execution_unknown": self.commands_execution_unknown,
                "in_flight": self.commands_in_flight,
                "queued": current_queue_depth,
                "scheduled_delayed": scheduled_delayed,
            },
        }

    def snapshot(self, current_queue_depth: int = 0, scheduled_delayed: int = 0) -> dict[str, Any]:
        cpu_pct, rss_mb = self.sample_resources()
        return {
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "counters": {
                "events_received": self.events_received,
                "events_deduplicated": self.events_deduplicated,
                "events_matched": self.events_matched,
                "events_unmatched": self.events_unmatched,
                "events_dropped": self.events_dropped,
                "commands_created": self.commands_created,
                "commands_dispatched": self.commands_dispatched,
                "commands_acknowledged": self.commands_acknowledged,
                "commands_rejected": self.commands_rejected,
                "commands_rejected_safety": self.commands_rejected_safety,
                "commands_dropped_queue": self.commands_dropped_queue,
                "commands_replaced": self.commands_replaced,
                "commands_coalesced": self.commands_coalesced,
                "commands_expired": self.commands_expired,
                "commands_failed": self.commands_failed,
                "commands_cancelled": self.commands_cancelled,
                "commands_execution_unknown": self.commands_execution_unknown,
                "commands_in_flight": self.commands_in_flight,
                "duplicate_acks_ignored": self.duplicate_acks_ignored,
                "current_queue_depth": current_queue_depth,
                "peak_queue_depth": self.peak_queue_depth,
            },
            "command_reconciliation": self.reconciliation(
                current_queue_depth=current_queue_depth,
                scheduled_delayed=scheduled_delayed,
            ),
            "latencies": {
                "normalization": self.normalization_ms.summary(),
                "rule_evaluation": self.rule_eval_ms.summary(),
                "queue_wait": self.queue_wait_ms.summary(),
                "command_dispatch": self.dispatch_ms.summary(),
                "acknowledgement": self.ack_ms.summary(),
                "end_to_end_software": self.e2e_ms.summary(),
            },
            "resources": {
                "cpu_percent": cpu_pct,
                "memory_rss_mb": rss_mb,
            },
        }

    def reset(self) -> None:
        self.events_received = 0
        self.events_deduplicated = 0
        self.events_matched = 0
        self.events_unmatched = 0
        self.events_dropped = 0
        self.commands_created = 0
        self.commands_dispatched = 0
        self.commands_acknowledged = 0
        self.commands_rejected_safety = 0
        self.commands_dropped_queue = 0
        self.commands_replaced = 0
        self.commands_coalesced = 0
        self.commands_expired = 0
        self.commands_failed = 0
        self.commands_cancelled = 0
        self.commands_execution_unknown = 0
        self.commands_in_flight = 0
        self.duplicate_acks_ignored = 0
        self.peak_queue_depth = 0
        for stat in (
            self.normalization_ms,
            self.rule_eval_ms,
            self.queue_wait_ms,
            self.dispatch_ms,
            self.ack_ms,
            self.e2e_ms,
        ):
            stat.reset()
