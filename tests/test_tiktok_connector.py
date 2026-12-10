"""Tests for TikTokLiveConnector error handling, backoff, and strict LIVE/SIM isolation."""

from __future__ import annotations

import asyncio

import pytest

from backend.connectors.base import ConnectionState
from backend.connectors.tiktok_connector import (
    TikTokLiveConnector,
    check_connector_compatibility,
    compute_backoff_delay,
    validate_tiktok_username,
)
from backend.models.config import TikTokConfig
from backend.models.events import NormalizedEvent
from backend.pipeline.normalizer import EventNormalizer


class UserNotFoundError(Exception):
    pass


class UserOfflineError(Exception):
    pass


class SignatureRateLimitError(Exception):
    pass


class WebcastBlockedError(Exception):
    pass


class FakeTikTokClient:
    def __init__(self, fail_exc: Exception) -> None:
        self.fail_exc = fail_exc
        self.listeners = []
        self.disconnected = False

    def add_listener(self, cls, fn) -> None:
        self.listeners.append((cls, fn))

    async def start(self, **kwargs) -> asyncio.Task:
        raise self.fail_exc

    async def disconnect(self, close_client: bool = False) -> None:
        self.disconnected = True


def test_username_validation_and_connector_compatibility() -> None:
    ok, cleaned = validate_tiktok_username("  @valid_user.99 ")
    assert ok is True and cleaned == "valid_user.99"

    assert validate_tiktok_username("")[0] is False
    assert validate_tiktok_username("bad user!@#")[0] is False
    assert validate_tiktok_username("a")[0] is False

    compat_ok, version, _msg = check_connector_compatibility()
    assert compat_ok is True
    assert version.startswith("7.")


def test_exponential_backoff_with_jitter_bounds() -> None:
    for attempt in range(1, 7):
        delay = compute_backoff_delay(attempt, base_delay_s=2.0, max_delay_s=30.0, jitter_ratio=0.25)
        expected_base = min(30.0, 2.0 * (2 ** (attempt - 1)))
        assert expected_base * 0.75 <= delay <= expected_base * 1.25


async def test_connector_handles_failures_without_silent_simulation_fallback() -> None:
    emitted: list[NormalizedEvent] = []

    async def on_event(ev: NormalizedEvent) -> None:
        emitted.append(ev)

    # 1. Invalid username rejected upfront
    conn = TikTokLiveConnector(
        TikTokConfig(reconnect_base_delay_s=0.5, reconnect_max_attempts=1),
        EventNormalizer(),
        on_event,
        client_factory=lambda u, c: FakeTikTokClient(UserNotFoundError("not found")),
    )
    with pytest.raises(ValueError):
        await conn.connect("invalid user!!!")
    assert conn.status().last_error_code == "invalid_username"
    assert emitted == []

    # 2. UserNotFoundError -> terminal ERROR (no retry, no simulated fallback)
    await conn.connect("missing_creator")
    await asyncio.sleep(0.15)
    assert conn.status().state == ConnectionState.ERROR
    assert conn.status().last_error_code == "user_not_found"
    assert emitted == []

    # 3. Platform block -> respected as terminal ERROR (no bypass attempt)
    conn_blocked = TikTokLiveConnector(
        TikTokConfig(reconnect_base_delay_s=0.5, reconnect_max_attempts=2),
        EventNormalizer(),
        on_event,
        client_factory=lambda u, c: FakeTikTokClient(WebcastBlockedError("blocked")),
    )
    await conn_blocked.connect("blocked_creator")
    await asyncio.sleep(0.15)
    assert conn_blocked.status().state == ConnectionState.ERROR
    assert conn_blocked.status().last_error_code == "platform_access_restricted"
    assert emitted == []

    # 4. Offline stream -> explicitly reports OFFLINE & schedules retry, NEVER emits fake events
    conn_offline = TikTokLiveConnector(
        TikTokConfig(reconnect_base_delay_s=0.5, reconnect_max_attempts=2),
        EventNormalizer(),
        on_event,
        client_factory=lambda u, c: FakeTikTokClient(UserOfflineError("offline")),
    )
    await conn_offline.connect("offline_creator")
    await asyncio.sleep(0.15)
    assert conn_offline.status().state == ConnectionState.OFFLINE
    assert conn_offline.status().last_error_code == "stream_offline"
    assert conn_offline.status().next_retry_in_s is not None
    assert emitted == []
    await conn_offline.disconnect()
