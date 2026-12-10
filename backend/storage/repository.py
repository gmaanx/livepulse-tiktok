"""Async SQLite repository with batched non-blocking writes and bounded retention."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

import aiosqlite

logger = logging.getLogger("livepulse.storage")


class SQLiteRepository:
    """Stores configuration, event history, and command audit logs without blocking device control."""

    def __init__(
        self,
        db_path: str | Path = "data/livepulse.db",
        *,
        batch_size: int = 50,
        flush_interval_s: float = 0.25,
        max_write_queue: int = 10000,
        max_memory_events: int = 500,
        db_retention_rows: int = 20000,
    ) -> None:
        self.db_path = Path(db_path)
        self.batch_size = batch_size
        self.flush_interval_s = flush_interval_s
        self.db_retention_rows = db_retention_rows
        self._conn: Optional[aiosqlite.Connection] = None
        self._write_queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(
            maxsize=max_write_queue
        )
        self._flush_task: Optional[asyncio.Task[None]] = None
        self._running = False
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=max_memory_events)
        self._dropped_writes: int = 0
        self._db_errors: int = 0

    async def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA synchronous=NORMAL;")
        await self._conn.execute("PRAGMA temp_store=MEMORY;")

        await self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_config (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS event_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL,
                timestamp REAL NOT NULL,
                source_mode TEXT NOT NULL,
                event_type TEXT NOT NULL,
                username TEXT,
                gift_id TEXT,
                gift_name TEXT,
                quantity INTEGER DEFAULT 0,
                matched_rule TEXT,
                target_channel INTEGER,
                command_id TEXT,
                command_status TEXT,
                latency_ms REAL DEFAULT 0.0,
                detail TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_event_logs_ts ON event_logs(timestamp DESC);
            CREATE INDEX IF NOT EXISTS idx_event_logs_type ON event_logs(event_type);

            CREATE TABLE IF NOT EXISTS command_logs (
                command_id TEXT PRIMARY KEY,
                event_id TEXT,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                source_mode TEXT NOT NULL,
                channel INTEGER NOT NULL,
                target_angle REAL NOT NULL,
                movement_duration_ms INTEGER NOT NULL,
                status TEXT NOT NULL,
                acknowledged_angle REAL,
                physically_verified INTEGER DEFAULT 0,
                simulated INTEGER DEFAULT 0,
                latency_ms REAL DEFAULT 0.0,
                message TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_command_logs_created ON command_logs(created_at DESC);
            """
        )
        # Safety requirement: on restart, mark any previously 'queued' or 'dispatched'
        # commands from a prior process as 'expired' so they are NEVER replayed.
        await self._conn.execute(
            """
            UPDATE command_logs
            SET status = 'expired',
                message = COALESCE(message, '') || ' [expired on restart]'
            WHERE status IN ('queued', 'dispatched')
            """
        )
        await self._conn.commit()

        # Pre-load a small slice of recent event logs into memory
        async with self._conn.execute(
            "SELECT * FROM event_logs ORDER BY id DESC LIMIT 200"
        ) as cursor:
            rows = await cursor.fetchall()
            for row in reversed(rows):
                self._recent_events.append(dict(row))

        self._running = True
        self._flush_task = asyncio.create_task(self._flush_loop(), name="sqlite-batch-writer")

    async def close(self) -> None:
        self._running = False
        if self._flush_task:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
            self._flush_task = None
        await self.flush_pending()
        if self._conn:
            await self._conn.close()
            self._conn = None

    async def save_config(self, config_dict: dict[str, Any]) -> None:
        if not self._conn:
            return
        try:
            await self._conn.execute(
                """
                INSERT INTO app_config (key, value_json, updated_at)
                VALUES ('active', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(config_dict, ensure_ascii=False), time.time()),
            )
            await self._conn.commit()
        except Exception as exc:
            self._db_errors += 1
            logger.error("Failed to persist configuration to SQLite: %s", exc)
            raise

    async def load_config(self) -> Optional[dict[str, Any]]:
        if not self._conn:
            return None
        try:
            async with self._conn.execute(
                "SELECT value_json FROM app_config WHERE key = 'active'"
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    return json.loads(row["value_json"])
        except Exception as exc:
            self._db_errors += 1
            logger.error("Failed to load configuration from SQLite: %s", exc)
        return None

    def record_event_log(self, entry: dict[str, Any]) -> None:
        """Non-blocking enqueue of an event log record + bounded in-memory ring buffer."""
        self._recent_events.append(entry)
        try:
            self._write_queue.put_nowait(("event", entry))
        except asyncio.QueueFull:
            self._dropped_writes += 1

    def record_command_log(self, entry: dict[str, Any]) -> None:
        """Non-blocking enqueue of a command audit record."""
        try:
            self._write_queue.put_nowait(("command", entry))
        except asyncio.QueueFull:
            self._dropped_writes += 1

    def get_recent_events_memory(
        self,
        *,
        limit: int = 100,
        event_type: Optional[str] = None,
        status: Optional[str] = None,
        channel: Optional[int] = None,
        search: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Fast in-memory filtered view for dashboard rendering without DB stalls."""
        results: list[dict[str, Any]] = []
        q = search.strip().lower() if search else None
        for item in reversed(self._recent_events):
            if event_type and item.get("event_type") != event_type:
                continue
            if status and item.get("command_status") != status:
                continue
            if channel is not None and item.get("target_channel") != channel:
                continue
            if q:
                haystack = " ".join(
                    str(item.get(k) or "")
                    for k in ("username", "gift_name", "matched_rule", "command_status", "detail", "event_type")
                ).lower()
                if q not in haystack:
                    continue
            results.append(item)
            if len(results) >= limit:
                break
        return results

    async def query_event_logs(
        self,
        *,
        limit: int = 100,
        event_type: Optional[str] = None,
        status: Optional[str] = None,
        channel: Optional[int] = None,
        search: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        if not self._conn:
            return self.get_recent_events_memory(
                limit=limit, event_type=event_type, status=status, channel=channel, search=search
            )
        await self.flush_pending()
        clauses = []
        params: list[Any] = []
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if status:
            clauses.append("command_status = ?")
            params.append(status)
        if channel is not None:
            clauses.append("target_channel = ?")
            params.append(channel)
        if search:
            like_q = f"%{search.strip()}%"
            clauses.append(
                "(username LIKE ? OR gift_name LIKE ? OR matched_rule LIKE ? OR detail LIKE ?)"
            )
            params.extend([like_q, like_q, like_q, like_q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        try:
            async with self._conn.execute(
                f"SELECT * FROM event_logs {where} ORDER BY id DESC LIMIT ?",
                params,
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]
        except Exception as exc:
            self._db_errors += 1
            logger.error("Failed querying event_logs: %s", exc)
            return self.get_recent_events_memory(
                limit=limit, event_type=event_type, status=status, channel=channel, search=search
            )

    async def query_command_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        if not self._conn:
            return []
        await self.flush_pending()
        try:
            async with self._conn.execute(
                "SELECT * FROM command_logs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]
        except Exception as exc:
            self._db_errors += 1
            logger.error("Failed querying command_logs: %s", exc)
            return []

    async def _flush_loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(self.flush_interval_s)
                await self.flush_pending()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._db_errors += 1
                logger.error("SQLite flush loop error: %s", exc)

    async def flush_pending(self) -> int:
        if not self._conn or self._write_queue.empty():
            return 0
        events_batch: list[tuple[Any, ...]] = []
        commands_batch: list[tuple[Any, ...]] = []
        count = 0
        while not self._write_queue.empty() and count < self.batch_size * 4:
            kind, payload = self._write_queue.get_nowait()
            count += 1
            if kind == "event":
                events_batch.append(
                    (
                        payload.get("event_id", ""),
                        payload.get("timestamp", time.time()),
                        payload.get("source_mode", "simulation"),
                        payload.get("event_type", ""),
                        payload.get("username", ""),
                        payload.get("gift_id"),
                        payload.get("gift_name"),
                        int(payload.get("quantity", 0)),
                        payload.get("matched_rule"),
                        payload.get("target_channel"),
                        payload.get("command_id"),
                        payload.get("command_status"),
                        float(payload.get("latency_ms", 0.0)),
                        payload.get("detail", ""),
                    )
                )
            elif kind == "command":
                commands_batch.append(
                    (
                        payload.get("command_id", ""),
                        payload.get("event_id"),
                        payload.get("created_at", time.time()),
                        payload.get("expires_at", time.time()),
                        payload.get("source_mode", "simulation"),
                        int(payload.get("channel", 0)),
                        float(payload.get("target_angle", 0.0)),
                        int(payload.get("movement_duration_ms", 0)),
                        payload.get("status", "queued"),
                        payload.get("acknowledged_angle"),
                        1 if payload.get("physically_verified") else 0,
                        1 if payload.get("simulated") else 0,
                        float(payload.get("latency_ms", 0.0)),
                        payload.get("message", ""),
                    )
                )

        try:
            if events_batch:
                await self._conn.executemany(
                    """
                    INSERT INTO event_logs (
                        event_id, timestamp, source_mode, event_type, username,
                        gift_id, gift_name, quantity, matched_rule, target_channel,
                        command_id, command_status, latency_ms, detail
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    events_batch,
                )
            if commands_batch:
                await self._conn.executemany(
                    """
                    INSERT INTO command_logs (
                        command_id, event_id, created_at, expires_at, source_mode,
                        channel, target_angle, movement_duration_ms, status,
                        acknowledged_angle, physically_verified, simulated, latency_ms, message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(command_id) DO UPDATE SET
                        status = excluded.status,
                        acknowledged_angle = excluded.acknowledged_angle,
                        physically_verified = excluded.physically_verified,
                        simulated = excluded.simulated,
                        latency_ms = excluded.latency_ms,
                        message = excluded.message
                    """,
                    commands_batch,
                )
            if events_batch or commands_batch:
                await self._conn.commit()
                await self._enforce_retention()
        except Exception as exc:
            self._db_errors += 1
            logger.error("Failed writing batch to SQLite: %s", exc)
        return count

    async def _enforce_retention(self) -> None:
        if not self._conn:
            return
        try:
            await self._conn.execute(
                """
                DELETE FROM event_logs
                WHERE id NOT IN (
                    SELECT id FROM event_logs ORDER BY id DESC LIMIT ?
                )
                """,
                (self.db_retention_rows,),
            )
            await self._conn.commit()
        except Exception:
            pass

    @property
    def stats(self) -> dict[str, int]:
        return {
            "pending_writes": self._write_queue.qsize(),
            "dropped_writes": self._dropped_writes,
            "db_errors": self._db_errors,
            "memory_events": len(self._recent_events),
        }
