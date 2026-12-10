"""Throttled WebSocket telemetry broadcaster that isolates device control from slow UI clients."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable, Optional

from fastapi import WebSocket

logger = logging.getLogger("livepulse.api.ws")


class DashboardBroadcaster:
    """
    Broadcasts throttled state snapshots and recent events to dashboard WebSocket clients.

    Performance guarantee:
    - Coalesces bursty pipeline state updates to at most `min_interval_s` (default 100ms / 10 Hz).
    - Uses bounded per-client send timeouts and drops stalled clients automatically.
    - Never blocks the TikTok listener or servo execution queues.
    """

    def __init__(
        self,
        snapshot_provider: Callable[[], dict[str, Any]],
        *,
        min_interval_s: float = 0.1,
        send_timeout_s: float = 0.5,
    ) -> None:
        self._snapshot_provider = snapshot_provider
        self._min_interval_s = min_interval_s
        self._send_timeout_s = send_timeout_s
        self._clients: set[WebSocket] = set()
        self._dirty_event = asyncio.Event()
        self._task: Optional[asyncio.Task[None]] = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._broadcast_loop(), name="dashboard-ws-broadcaster")

    async def stop(self) -> None:
        self._running = False
        self._dirty_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        for ws in list(self._clients):
            try:
                await ws.close()
            except Exception:
                pass
        self._clients.clear()

    async def register(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        try:
            initial = json.dumps({"type": "snapshot", "data": self._snapshot_provider()}, default=str)
            await asyncio.wait_for(ws.send_text(initial), timeout=self._send_timeout_s)
        except Exception:
            self._clients.discard(ws)

    def unregister(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    def mark_dirty(self) -> None:
        if self._clients:
            self._dirty_event.set()

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def _broadcast_loop(self) -> None:
        while self._running:
            try:
                try:
                    await asyncio.wait_for(self._dirty_event.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
                self._dirty_event.clear()

                if not self._clients:
                    continue

                payload = json.dumps(
                    {"type": "snapshot", "data": self._snapshot_provider()},
                    default=str,
                )
                dead: list[WebSocket] = []
                for ws in list(self._clients):
                    try:
                        await asyncio.wait_for(ws.send_text(payload), timeout=self._send_timeout_s)
                    except Exception:
                        dead.append(ws)
                for ws in dead:
                    self._clients.discard(ws)

                await asyncio.sleep(self._min_interval_s)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("Dashboard broadcast loop error: %s", exc)
                await asyncio.sleep(0.25)
