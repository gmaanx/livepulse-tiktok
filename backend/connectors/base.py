"""Abstract interface for live event source connectors."""

from __future__ import annotations

import abc
from enum import Enum
from typing import Awaitable, Callable, Optional

from pydantic import BaseModel

from backend.models.events import NormalizedEvent, SourceMode

EventCallback = Callable[[NormalizedEvent], Awaitable[None]]


class ConnectionState(str, Enum):
    IDLE = "idle"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    OFFLINE = "offline"
    STREAM_ENDED = "stream_ended"
    RATE_LIMITED = "rate_limited"
    ERROR = "error"
    DISCONNECTED = "disconnected"


class ConnectorStatus(BaseModel):
    provider: str
    mode: SourceMode
    unofficial_api: bool = True
    state: ConnectionState = ConnectionState.IDLE
    username: str = ""
    room_id: Optional[str] = None
    connected_at: Optional[float] = None
    last_event_at: Optional[float] = None
    reconnect_attempt: int = 0
    next_retry_in_s: Optional[float] = None
    last_error: Optional[str] = None
    last_error_code: Optional[str] = None
    connector_version: str = "unknown"
    disclosure: str = (
        "Uses unofficial TikTokLive community library (Modified AGPL-3.0) with EulerStream signing. "
        "No official TikTok LIVE API SLA; subject to upstream protocol changes and rate limits."
    )


class EventSourceConnector(abc.ABC):
    """Pluggable connector contract so TikTok providers can be swapped without core changes."""

    @abc.abstractmethod
    async def connect(self, username: str) -> None:
        """Start connecting to a target stream."""

    @abc.abstractmethod
    async def disconnect(self) -> None:
        """Cleanly disconnect and stop automatic reconnection."""

    @abc.abstractmethod
    def status(self) -> ConnectorStatus:
        """Return current connection status snapshot."""
