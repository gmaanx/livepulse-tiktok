"""Event normalizer converting TikTokLive objects and simulator payloads into NormalizedEvent."""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Optional

from backend.models.events import EventType, GiftMetadata, NormalizedEvent, SourceMode

logger = logging.getLogger("livepulse.normalizer")


def normalize_gift_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def _safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _safe_int(value: Any, default: int = 0, minimum: int = 0) -> int:
    try:
        parsed = int(value)
        return max(minimum, parsed)
    except (TypeError, ValueError):
        return default


def _extract_user(obj: Any) -> tuple[str, str]:
    """Safely extract (user_id, username) from TikTokLive protobuf user objects or dicts."""
    if obj is None:
        return "anonymous", "anonymous"
    if isinstance(obj, dict):
        uid = _safe_str(obj.get("user_id") or obj.get("id") or obj.get("uid"), "anonymous")
        uname = _safe_str(
            obj.get("unique_id") or obj.get("username") or obj.get("nickname"), uid
        )
        return uid, uname

    uid = _safe_str(
        getattr(obj, "id", None)
        or getattr(obj, "user_id", None)
        or getattr(obj, "sec_uid", None),
        "anonymous",
    )
    uname = _safe_str(
        getattr(obj, "unique_id", None)
        or getattr(obj, "username", None)
        or getattr(obj, "nickname", None),
        uid,
    )
    return uid, uname


def _extract_msg_id(obj: Any) -> Optional[str]:
    common = getattr(obj, "common", None)
    if common is not None:
        mid = getattr(common, "msg_id", None)
        if mid:
            return str(mid)
    if isinstance(obj, dict):
        mid = obj.get("msg_id") or obj.get("event_id")
        if mid:
            return str(mid)
    return None


def _extract_room_id(obj: Any) -> Optional[str]:
    rid = getattr(obj, "room_id", None)
    if rid:
        return str(rid)
    common = getattr(obj, "common", None)
    if common is not None and getattr(common, "room_id", None):
        return str(common.room_id)
    if isinstance(obj, dict) and obj.get("room_id"):
        return str(obj["room_id"])
    return None


def _build_dedup_key(parts: list[str]) -> str:
    joined = "|".join(parts)
    if len(joined) <= 128:
        return joined
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


class EventNormalizer:
    """Safely normalizes raw TikTokLive SDK events or simulation dictionaries."""

    def normalize_dict(
        self,
        payload: dict[str, Any],
        *,
        source_mode: SourceMode = SourceMode.SIMULATION,
    ) -> Optional[NormalizedEvent]:
        """Normalize a structured dictionary payload (from Simulation Lab or tests)."""
        if not isinstance(payload, dict):
            logger.warning("Rejected non-dict event payload: %s", type(payload).__name__)
            return None

        raw_type = _safe_str(payload.get("event_type")).lower()
        try:
            event_type = EventType(raw_type)
        except ValueError:
            logger.warning("Rejected unsupported event_type: %r", raw_type)
            return None

        now_mono = time.perf_counter()
        ts = float(payload.get("timestamp") or time.time())
        user_id = _safe_str(payload.get("user_id") or payload.get("username"), "sim_user")
        username = _safe_str(payload.get("username") or payload.get("user_id"), user_id)
        room_id = _safe_str(payload.get("room_id"), "") or None
        raw_seq = payload.get("raw_seq")
        if raw_seq is not None:
            raw_seq = _safe_int(raw_seq, default=0, minimum=0)

        gift_meta: Optional[GiftMetadata] = None
        like_count = 0
        comment_text: Optional[str] = None

        if event_type == EventType.GIFT:
            gift_id = _safe_str(payload.get("gift_id"))
            gift_name = _safe_str(payload.get("gift_name"))
            if not gift_id and not gift_name:
                logger.warning("Dropped malformed gift payload missing gift_id and gift_name")
                return None
            gift_id = gift_id or normalize_gift_name(gift_name)
            gift_name = gift_name or f"Gift {gift_id}"
            repeat_count = _safe_int(payload.get("repeat_count", 1), default=1, minimum=1)
            streakable = bool(payload.get("streakable", False))
            if "repeat_end" in payload:
                repeat_end = bool(payload["repeat_end"])
            elif "streaking" in payload:
                repeat_end = not bool(payload["streaking"])
            else:
                repeat_end = not streakable
            streaking = bool(streakable and not repeat_end)
            streak_id = _safe_str(payload.get("streak_id") or payload.get("group_id")) or None
            diamond_count = _safe_int(payload.get("diamond_count", 0), default=0, minimum=0)
            gift_meta = GiftMetadata(
                gift_id=gift_id,
                gift_name=gift_name,
                normalized_name=normalize_gift_name(gift_name),
                diamond_count=diamond_count,
                repeat_count=repeat_count,
                repeat_end=repeat_end,
                streakable=streakable,
                streaking=streaking,
                streak_id=streak_id,
            )
            explicit_key = _safe_str(payload.get("dedup_key") or payload.get("msg_id"))
            if explicit_key:
                dedup_key = explicit_key
            else:
                dedup_key = _build_dedup_key(
                    [
                        source_mode.value,
                        "gift",
                        user_id,
                        gift_meta.gift_id,
                        gift_meta.streak_id or f"t{int(ts * 1000)}",
                        str(gift_meta.repeat_count),
                        "end" if gift_meta.repeat_end else "mid",
                    ]
                )
        elif event_type == EventType.LIKE:
            like_count = _safe_int(payload.get("like_count", payload.get("count", 1)), default=1, minimum=1)
            dedup_key = _safe_str(payload.get("dedup_key") or payload.get("msg_id")) or _build_dedup_key(
                [source_mode.value, "like", user_id, str(like_count), str(payload.get("event_id") or time.time_ns())]
            )
        elif event_type == EventType.COMMENT:
            comment_text = _safe_str(payload.get("comment_text", payload.get("comment", "")))
            if not comment_text:
                logger.warning("Dropped empty comment payload")
                return None
            dedup_key = _safe_str(payload.get("dedup_key") or payload.get("msg_id")) or _build_dedup_key(
                [source_mode.value, "comment", user_id, comment_text, str(payload.get("event_id") or time.time_ns())]
            )
        else:
            dedup_key = _safe_str(payload.get("dedup_key") or payload.get("msg_id")) or _build_dedup_key(
                [source_mode.value, event_type.value, user_id, str(payload.get("event_id") or time.time_ns())]
            )

        event_id = _safe_str(payload.get("event_id")) or None
        kwargs: dict[str, Any] = {
            "dedup_key": dedup_key,
            "event_type": event_type,
            "source_mode": source_mode,
            "timestamp": ts,
            "received_at_monotonic": now_mono,
            "user_id": user_id,
            "username": username,
            "room_id": room_id,
            "gift": gift_meta,
            "like_count": like_count,
            "comment_text": comment_text,
            "raw_seq": raw_seq,
            "raw_summary": {k: v for k, v in payload.items() if k not in ("raw_summary",)},
        }
        if event_id:
            kwargs["event_id"] = event_id
        return NormalizedEvent(**kwargs)

    def normalize_tiktok_event(self, event_type: EventType, raw_event: Any) -> Optional[NormalizedEvent]:
        """Safely convert a live TikTokLive v7.x event object into NormalizedEvent."""
        now_mono = time.perf_counter()
        try:
            user_id, username = _extract_user(getattr(raw_event, "user", None))
            room_id = _extract_room_id(raw_event)
            msg_id = _extract_msg_id(raw_event)

            if event_type == EventType.GIFT:
                gift_obj = getattr(raw_event, "gift", None)
                gift_id = _safe_str(
                    getattr(raw_event, "gift_id", None)
                    or (getattr(gift_obj, "id", None) if gift_obj is not None else None)
                )
                gift_name = _safe_str(
                    (getattr(gift_obj, "name", None) if gift_obj is not None else None)
                    or (getattr(gift_obj, "describe", None) if gift_obj is not None else None)
                )
                if not gift_id and not gift_name:
                    logger.warning("Ignoring malformed TikTok GiftEvent with missing gift identity")
                    return None
                gift_id = gift_id or normalize_gift_name(gift_name)
                gift_name = gift_name or f"Gift #{gift_id}"
                diamond_count = _safe_int(
                    getattr(gift_obj, "diamond_count", 0) if gift_obj is not None else 0,
                    default=0,
                    minimum=0,
                )
                repeat_count = _safe_int(
                    getattr(raw_event, "repeat_count", 1) or getattr(raw_event, "combo_count", 1),
                    default=1,
                    minimum=1,
                )
                repeat_end_raw = getattr(raw_event, "repeat_end", None)
                streaking_prop = False
                try:
                    streaking_prop = bool(getattr(raw_event, "streaking", False))
                except Exception:
                    streaking_prop = False

                gift_type = _safe_int(getattr(gift_obj, "type", 0) if gift_obj is not None else 0)
                streakable = bool(
                    getattr(gift_obj, "streakable", False)
                    or gift_type == 1
                    or streaking_prop
                )
                if repeat_end_raw is None:
                    repeat_end = not streaking_prop
                else:
                    repeat_end = bool(repeat_end_raw)
                if not streakable:
                    repeat_end = True
                    streaking_prop = False

                group_id = _safe_str(
                    getattr(raw_event, "group_id", None) or getattr(raw_event, "order_id", None)
                ) or None

                gift_meta = GiftMetadata(
                    gift_id=gift_id,
                    gift_name=gift_name,
                    normalized_name=normalize_gift_name(gift_name),
                    diamond_count=diamond_count,
                    repeat_count=repeat_count,
                    repeat_end=repeat_end,
                    streakable=streakable,
                    streaking=streaking_prop,
                    streak_id=group_id,
                )
                dedup_key = (
                    f"live|gift|{msg_id}"
                    if msg_id
                    else _build_dedup_key(
                        [
                            "live",
                            "gift",
                            user_id,
                            gift_meta.gift_id,
                            gift_meta.streak_id or "default",
                            str(gift_meta.repeat_count),
                            "end" if gift_meta.repeat_end else "mid",
                        ]
                    )
                )
                return NormalizedEvent(
                    dedup_key=dedup_key,
                    event_type=EventType.GIFT,
                    source_mode=SourceMode.LIVE,
                    received_at_monotonic=now_mono,
                    user_id=user_id,
                    username=username,
                    room_id=room_id,
                    gift=gift_meta,
                    raw_summary={
                        "msg_id": msg_id,
                        "gift_id": gift_id,
                        "gift_name": gift_name,
                        "repeat_count": repeat_count,
                        "repeat_end": repeat_end,
                        "streakable": streakable,
                        "group_id": group_id,
                    },
                )

            if event_type == EventType.LIKE:
                count = _safe_int(getattr(raw_event, "count", 1), default=1, minimum=1)
                dedup_key = (
                    f"live|like|{msg_id}"
                    if msg_id
                    else _build_dedup_key(["live", "like", user_id, str(count), str(time.time_ns())])
                )
                return NormalizedEvent(
                    dedup_key=dedup_key,
                    event_type=EventType.LIKE,
                    source_mode=SourceMode.LIVE,
                    received_at_monotonic=now_mono,
                    user_id=user_id,
                    username=username,
                    room_id=room_id,
                    like_count=count,
                    raw_summary={"msg_id": msg_id, "count": count, "total": getattr(raw_event, "total", None)},
                )

            if event_type == EventType.COMMENT:
                text = _safe_str(
                    getattr(raw_event, "comment", None) or getattr(raw_event, "content", None)
                )
                if not text:
                    return None
                dedup_key = (
                    f"live|comment|{msg_id}"
                    if msg_id
                    else _build_dedup_key(["live", "comment", user_id, text, str(time.time_ns())])
                )
                return NormalizedEvent(
                    dedup_key=dedup_key,
                    event_type=EventType.COMMENT,
                    source_mode=SourceMode.LIVE,
                    received_at_monotonic=now_mono,
                    user_id=user_id,
                    username=username,
                    room_id=room_id,
                    comment_text=text,
                    raw_summary={"msg_id": msg_id, "comment": text[:200]},
                )

            if event_type in (EventType.FOLLOW, EventType.SHARE):
                dedup_key = (
                    f"live|{event_type.value}|{msg_id}"
                    if msg_id
                    else _build_dedup_key(["live", event_type.value, user_id, str(time.time_ns())])
                )
                return NormalizedEvent(
                    dedup_key=dedup_key,
                    event_type=event_type,
                    source_mode=SourceMode.LIVE,
                    received_at_monotonic=now_mono,
                    user_id=user_id,
                    username=username,
                    room_id=room_id,
                    raw_summary={"msg_id": msg_id},
                )

            if event_type in (EventType.CONNECT, EventType.DISCONNECT, EventType.LIVE_END):
                uname = _safe_str(getattr(raw_event, "unique_id", None), username)
                dedup_key = _build_dedup_key(
                    ["live", event_type.value, uname, room_id or "none", str(time.time_ns())]
                )
                return NormalizedEvent(
                    dedup_key=dedup_key,
                    event_type=event_type,
                    source_mode=SourceMode.LIVE,
                    received_at_monotonic=now_mono,
                    user_id=uname,
                    username=uname,
                    room_id=room_id,
                    raw_summary={"room_id": room_id, "unique_id": uname},
                )
        except Exception as exc:
            logger.error("Failed normalizing TikTok event (%s): %s", event_type.value, exc)
            return None
        return None
