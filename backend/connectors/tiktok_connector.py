"""
TikTok LIVE connector adapter built on the unofficial TikTokLive v7.x library.

UNOFFICIAL API DISCLOSURE:
- TikTokLive is an unofficial, reverse-engineered community library licensed under Modified AGPL-3.0.
- Request signing relies on EulerStream endpoints and may be subject to rate limits or API changes.
- LivePulse does NOT bypass platform security controls, age gates, blocks, or captchas.
- LivePulse NEVER silently falls back to simulated events when a real TikTok connection fails.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import logging
import random
import re
import time
from typing import Any, Callable, Optional

from backend.connectors.base import (
    ConnectionState,
    ConnectorStatus,
    EventCallback,
    EventSourceConnector,
)
from backend.errors import format_tiktok_error
from backend.models.config import TikTokConfig
from backend.models.events import EventType, SourceMode
from backend.pipeline.normalizer import EventNormalizer

logger = logging.getLogger("livepulse.connector.tiktok")

USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{2,24}$")


def validate_tiktok_username(username: str) -> tuple[bool, str]:
    cleaned = username.strip().lstrip("@")
    if not cleaned:
        return False, "TikTok username cannot be empty."
    if not USERNAME_RE.match(cleaned):
        return (
            False,
            f"Invalid TikTok username '{cleaned}'. Use 2-24 letters, digits, dots, or underscores.",
        )
    return True, cleaned


def compute_backoff_delay(
    attempt: int,
    base_delay_s: float = 2.0,
    max_delay_s: float = 60.0,
    jitter_ratio: float = 0.25,
) -> float:
    """Exponential backoff with bounded symmetric jitter."""
    exp = min(max_delay_s, base_delay_s * (2 ** max(0, attempt - 1)))
    jitter = exp * jitter_ratio
    return round(max(0.25, exp + random.uniform(-jitter, jitter)), 3)


def check_connector_compatibility() -> tuple[bool, str, str]:
    """Verify installed TikTokLive package and required event/client symbols exist."""
    try:
        version = importlib.metadata.version("TikTokLive")
    except Exception:
        return False, "not-installed", "TikTokLive package is not installed in the active environment."

    try:
        from TikTokLive import TikTokLiveClient
        from TikTokLive.events import (
            CommentEvent,
            ConnectEvent,
            DisconnectEvent,
            FollowEvent,
            GiftEvent,
            LikeEvent,
            LiveEndEvent,
            ShareEvent,
        )
        required = [
            TikTokLiveClient,
            GiftEvent,
            LikeEvent,
            CommentEvent,
            FollowEvent,
            ShareEvent,
            ConnectEvent,
            DisconnectEvent,
            LiveEndEvent,
        ]
        if any(sym is None for sym in required) or not hasattr(TikTokLiveClient, "start"):
            return (
                False,
                version,
                f"Installed TikTokLive {version} is missing required v7.x event or client APIs.",
            )
        return True, version, "ok"
    except Exception as exc:
        return False, version, f"Incompatible TikTokLive {version}: {exc}"


class TikTokLiveConnector(EventSourceConnector):
    """
    Production-oriented adapter for TikTokLive v7.x with:
    - Strict username validation & connector compatibility check
    - Normalized Gift, Like, Comment, Follow, Share, Connect, Disconnect, and LiveEnd events
    - Explicit handling of offline rooms, rate limits, blocks, and version mismatches
    - Exponential backoff + jitter reconnection loop
    - Zero silent fallback to simulated data
    """

    def __init__(
        self,
        config: TikTokConfig,
        normalizer: EventNormalizer,
        on_event: EventCallback,
        on_interruption: Optional[Callable[[], None]] = None,
        client_factory: Optional[Callable[[str, TikTokConfig], Any]] = None,
    ) -> None:
        self.config = config
        self.normalizer = normalizer
        self._on_event = on_event
        self._on_interruption = on_interruption
        self._client_factory = client_factory

        compat_ok, version, compat_msg = check_connector_compatibility()
        self._compat_ok = compat_ok
        self._compat_msg = compat_msg
        self._status = ConnectorStatus(
            provider="TikTokLive (unofficial)",
            mode=SourceMode.LIVE,
            unofficial_api=True,
            state=ConnectionState.IDLE if compat_ok else ConnectionState.ERROR,
            last_error=None if compat_ok else compat_msg,
            last_error_code=None if compat_ok else "connector_incompatible",
            connector_version=version,
        )

        self._client: Any = None
        self._runner_task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._active_username: str = ""

    def update_config(self, config: TikTokConfig) -> None:
        self.config = config

    def status(self) -> ConnectorStatus:
        return self._status.model_copy()

    async def connect(self, username: str) -> None:
        valid, cleaned_or_err = validate_tiktok_username(username)
        if not valid:
            self._status.state = ConnectionState.ERROR
            self._status.last_error = cleaned_or_err
            self._status.last_error_code = "invalid_username"
            raise ValueError(cleaned_or_err)

        if not self._compat_ok and self._client_factory is None:
            self._status.state = ConnectionState.ERROR
            self._status.last_error = self._compat_msg
            self._status.last_error_code = "connector_incompatible"
            raise RuntimeError(self._compat_msg)

        await self.disconnect()
        self._stop_event.clear()
        self._active_username = cleaned_or_err
        self._status.username = cleaned_or_err
        self._status.room_id = None
        self._status.reconnect_attempt = 0
        self._status.next_retry_in_s = None
        self._status.last_error = None
        self._status.last_error_code = None
        self._status.state = ConnectionState.CONNECTING

        self._runner_task = asyncio.create_task(
            self._supervise_connection(cleaned_or_err),
            name=f"tiktok-live-{cleaned_or_err}",
        )

    async def disconnect(self) -> None:
        self._stop_event.set()
        if self._client is not None:
            try:
                await self._client.disconnect(close_client=True)
            except TypeError:
                try:
                    await self._client.disconnect()
                except Exception:
                    pass
            except Exception as exc:
                logger.debug("Ignoring TikTok client disconnect error: %s", exc)
            self._client = None

        if self._runner_task is not None:
            self._runner_task.cancel()
            try:
                await self._runner_task
            except asyncio.CancelledError:
                pass
            self._runner_task = None

        if self._status.state not in (ConnectionState.IDLE, ConnectionState.ERROR):
            self._status.state = ConnectionState.DISCONNECTED
        self._status.next_retry_in_s = None
        self._status.connected_at = None

    def _build_real_client(self, username: str) -> Any:
        from TikTokLive import TikTokLiveClient
        from TikTokLive.client.web.web_settings import WebDefaults

        if self.config.sign_api_key:
            WebDefaults.tiktok_sign_api_key = self.config.sign_api_key

        return TikTokLiveClient(unique_id=f"@{username}")

    def _register_handlers(self, client: Any) -> None:
        from TikTokLive.events import (
            CommentEvent,
            ConnectEvent,
            DisconnectEvent,
            FollowEvent,
            GiftEvent,
            LikeEvent,
            LiveEndEvent,
            ShareEvent,
        )

        async def _dispatch(event_type: EventType, raw: Any) -> None:
            self._status.last_event_at = time.time()
            if event_type == EventType.CONNECT:
                self._status.state = ConnectionState.CONNECTED
                self._status.connected_at = time.time()
                self._status.reconnect_attempt = 0
                self._status.next_retry_in_s = None
                self._status.last_error = None
                self._status.last_error_code = None
                rid = getattr(raw, "room_id", None)
                if rid:
                    self._status.room_id = str(rid)
            elif event_type == EventType.LIVE_END:
                self._status.state = ConnectionState.STREAM_ENDED
                if self._on_interruption:
                    self._on_interruption()
            elif event_type == EventType.DISCONNECT:
                if self._on_interruption:
                    self._on_interruption()

            normalized = self.normalizer.normalize_tiktok_event(event_type, raw)
            if normalized is not None:
                await self._on_event(normalized)

        event_bindings = [
            (GiftEvent, EventType.GIFT),
            (LikeEvent, EventType.LIKE),
            (CommentEvent, EventType.COMMENT),
            (FollowEvent, EventType.FOLLOW),
            (ShareEvent, EventType.SHARE),
            (ConnectEvent, EventType.CONNECT),
            (DisconnectEvent, EventType.DISCONNECT),
            (LiveEndEvent, EventType.LIVE_END),
        ]

        for cls, ev_type in event_bindings:
            async def _handler(raw_ev: Any, _t: EventType = ev_type) -> None:
                try:
                    await _dispatch(_t, raw_ev)
                except Exception as exc:
                    logger.error("Unhandled error processing TikTok %s event: %s", _t.value, exc)

            client.add_listener(cls, _handler)

    def _classify_error(self, exc: Exception) -> tuple[ConnectionState, str, bool]:
        """
        Classify TikTokLive errors into (state, error_code, should_retry).
        Respects platform access controls: never tries to bypass blocks or age gates.
        """
        name = type(exc).__name__
        msg = str(exc)

        if name == "UserNotFoundError":
            return ConnectionState.ERROR, "user_not_found", False
        if name == "AgeRestrictedError":
            return ConnectionState.ERROR, "age_restricted", False
        if name in ("WebcastBlockedError", "WebcastBlocked200Error", "PremiumEndpointError"):
            return ConnectionState.ERROR, "platform_access_restricted", False
        if name == "UserOfflineError":
            return ConnectionState.OFFLINE, "stream_offline", True
        if name == "SignatureRateLimitError":
            return ConnectionState.RATE_LIMITED, "rate_limited", True
        if name in ("SignAPIError", "SignatureMissingTokensError", "UnexpectedSignatureError"):
            return ConnectionState.RECONNECTING, "sign_service_error", True
        if isinstance(exc, (AttributeError, ImportError, TypeError)):
            return ConnectionState.ERROR, "connector_incompatibility", False
        return ConnectionState.RECONNECTING, f"connection_error:{name}:{msg[:40]}", True

    async def _supervise_connection(self, username: str) -> None:
        attempt = 0
        while not self._stop_event.is_set():
            attempt += 1
            self._status.reconnect_attempt = attempt - 1
            self._status.state = (
                ConnectionState.CONNECTING if attempt == 1 else ConnectionState.RECONNECTING
            )
            self._status.next_retry_in_s = None

            try:
                client = (
                    self._client_factory(username, self.config)
                    if self._client_factory is not None
                    else self._build_real_client(username)
                )
                self._client = client
                self._register_handlers(client)

                logger.info("Connecting to TikTok LIVE stream '@%s' (attempt %d)", username, attempt)
                task = await client.start(fetch_live_check=True)
                await task

                # Normal termination (stream ended or clean disconnect)
                if self._stop_event.is_set():
                    break
                if self._status.state == ConnectionState.STREAM_ENDED:
                    logger.info("TikTok LIVE stream '@%s' ended.", username)
                    break

                if self._on_interruption:
                    self._on_interruption()
                should_retry = True
                self._status.state = ConnectionState.RECONNECTING
                self._status.last_error = "Stream connection closed unexpectedly"
                self._status.last_error_code = "unexpected_disconnect"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._on_interruption:
                    self._on_interruption()
                state, code, should_retry = self._classify_error(exc)
                self._status.state = state
                self._status.last_error = format_tiktok_error(code, exc, username)
                self._status.last_error_code = code
                logger.warning(
                    "TikTok LIVE '@%s' error [%s] (retry=%s): %s",
                    username,
                    code,
                    should_retry,
                    exc,
                )
                if not should_retry:
                    break
            finally:
                if self._client is not None:
                    try:
                        await self._client.disconnect(close_client=True)
                    except Exception:
                        pass
                    self._client = None

            if self._stop_event.is_set():
                break

            max_attempts = self.config.reconnect_max_attempts
            if max_attempts > 0 and attempt >= max_attempts:
                self._status.state = ConnectionState.ERROR
                self._status.last_error = f"Max reconnect attempts ({max_attempts}) reached"
                self._status.last_error_code = "max_retries_exceeded"
                break

            delay = compute_backoff_delay(
                attempt=attempt,
                base_delay_s=self.config.reconnect_base_delay_s,
                max_delay_s=self.config.reconnect_max_delay_s,
            )
            if self._status.state == ConnectionState.RATE_LIMITED:
                delay = max(delay, 15.0)
            self._status.next_retry_in_s = delay
            logger.info("Retrying TikTok LIVE '@%s' in %.2fs", username, delay)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                break
            except asyncio.TimeoutError:
                continue
