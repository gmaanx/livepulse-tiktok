"""Actionable, human-readable error messages for operators without leaking raw tracebacks."""

from __future__ import annotations

import ipaddress
import re
from typing import Any

import httpx

SECRET_SENTINEL = "__LIVEPULSE_SECRET_UNCHANGED__"
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]+$")


def validate_host_value(host: str, field_name: str = "host") -> str:
    cleaned = host.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")
    if "://" in cleaned or "/" in cleaned or any(ch.isspace() for ch in cleaned):
        raise ValueError(
            f"Invalid {field_name} '{cleaned}'. Enter only an IP address or hostname (for example 127.0.0.1 or 192.168.1.50), without http:// or paths."
        )
    if not _SAFE_HOST_RE.match(cleaned):
        raise ValueError(f"Invalid characters in {field_name} '{cleaned}'.")
    return cleaned


def is_local_or_private_host(host: str) -> bool:
    """Restrict local simulator control proxy to loopback or RFC1918/link-local LAN addresses."""
    cleaned = host.strip().lower()
    if cleaned in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(cleaned)
        return ip.is_loopback or ip.is_private or ip.is_link_local
    except ValueError:
        return cleaned.endswith(".local")


def format_transport_error(
    exc: Exception,
    *,
    protocol: str,
    host: str,
    port: int,
    timeout_ms: int,
) -> tuple[str, bool]:
    """
    Convert a transport exception into (actionable_message, outcome_unknown).

    outcome_unknown=True means bytes may already have reached the microcontroller,
    so physical servo motion cannot be ruled out.
    """
    if isinstance(exc, (httpx.ConnectTimeout, httpx.ConnectError)):
        return (
            f"Cannot reach microcontroller via {protocol.upper()} at {host}:{port}. "
            f"Verify the device or Virtual MCU is powered on, on the same LAN, and listening on port {port}.",
            False,
        )
    if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout, TimeoutError)):
        return (
            f"No acknowledgement received from {host}:{port} within {timeout_ms} ms. "
            f"Execution status is UNKNOWN — check the physical servo before retrying.",
            True,
        )
    if isinstance(exc, (httpx.NetworkError, httpx.ProtocolError)):
        return (
            f"Network link dropped while communicating with {host}:{port} ({type(exc).__name__}). "
            f"Execution status is UNKNOWN until device heartbeat recovers.",
            True,
        )
    msg = str(exc).strip() or type(exc).__name__
    unknown = getattr(exc, "outcome_unknown", False)
    return msg, bool(unknown)


def format_tiktok_error(code: str, raw_exc: Any, username: str) -> str:
    """Translate TikTokLive SDK exceptions into clear operator guidance."""
    if code == "invalid_username":
        return f"Invalid TikTok username '{username}'. Use 2–24 letters, digits, dots, or underscores without '@'."
    if code == "user_not_found":
        return f"TikTok account '@{username}' was not found. Double-check the creator handle."
    if code == "stream_offline":
        return f"Creator '@{username}' is currently offline. LivePulse will retry automatically with backoff."
    if code == "rate_limited":
        return (
            "TikTokLive / EulerStream signing service rate limit reached. "
            "Wait for automatic backoff or configure an EulerStream API key in Settings."
        )
    if code == "platform_access_restricted":
        return (
            f"TikTok restricted access to '@{username}' (age-restricted, private, or blocked). "
            "LivePulse respects platform access controls and will not attempt to bypass them."
        )
    if code == "age_restricted":
        return f"Stream '@{username}' is age-restricted and cannot be read anonymously."
    if code == "connector_incompatibility":
        return (
            "Installed TikTokLive connector is incompatible with LivePulse. "
            "Reinstall dependencies with: pip install -r requirements.txt"
        )
    if code == "sign_service_error":
        return (
            "External TikTokLive signing service (EulerStream) returned an error. "
            "LivePulse will retry with exponential backoff."
        )
    detail = str(raw_exc).strip() or type(raw_exc).__name__
    return f"TikTok LIVE connection interrupted for '@{username}': {detail}"
