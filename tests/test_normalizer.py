"""Tests for EventNormalizer across all supported event types and malformed inputs."""

from __future__ import annotations

from types import SimpleNamespace

from backend.models.events import EventType, SourceMode
from backend.pipeline.normalizer import EventNormalizer


def test_normalize_all_supported_dict_events() -> None:
    norm = EventNormalizer()

    cases = [
        {"event_type": "gift", "username": "alice", "gift_id": "5655", "gift_name": "  Rose  ", "repeat_count": 3, "streakable": True, "repeat_end": False},
        {"event_type": "like", "username": "bob", "like_count": 20},
        {"event_type": "comment", "username": "carol", "comment_text": "hello !pulse"},
        {"event_type": "follow", "username": "dave"},
        {"event_type": "share", "username": "eve"},
        {"event_type": "connect", "username": "host1", "room_id": "999"},
        {"event_type": "disconnect", "username": "host1"},
        {"event_type": "live_end", "username": "host1"},
    ]

    for payload in cases:
        ev = norm.normalize_dict(payload, source_mode=SourceMode.SIMULATION)
        assert ev is not None
        assert ev.event_type == EventType(payload["event_type"])
        assert ev.source_mode == SourceMode.SIMULATION

    gift_ev = norm.normalize_dict(cases[0])
    assert gift_ev is not None and gift_ev.gift is not None
    assert gift_ev.gift.normalized_name == "rose"
    assert gift_ev.gift.repeat_count == 3
    assert gift_ev.gift.streaking is True


def test_normalize_rejects_malformed_payloads() -> None:
    norm = EventNormalizer()
    assert norm.normalize_dict("not-a-dict") is None  # type: ignore[arg-type]
    assert norm.normalize_dict({"event_type": "unknown_type"}) is None
    assert norm.normalize_dict({"event_type": "gift"}) is None  # missing gift_id & gift_name
    assert norm.normalize_dict({"event_type": "comment", "comment_text": "   "}) is None


def test_normalize_tiktok_sdk_like_objects() -> None:
    norm = EventNormalizer()

    raw_gift = SimpleNamespace(
        common=SimpleNamespace(msg_id=123456, room_id=7777),
        user=SimpleNamespace(id=101, unique_id="tiktok_user"),
        gift_id=5655,
        gift=SimpleNamespace(name="Rose", diamond_count=1, type=1),
        repeat_count=4,
        repeat_end=0,
        streaking=True,
        group_id=98765,
    )
    ev = norm.normalize_tiktok_event(EventType.GIFT, raw_gift)
    assert ev is not None
    assert ev.source_mode == SourceMode.LIVE
    assert ev.username == "tiktok_user"
    assert ev.gift is not None
    assert ev.gift.gift_id == "5655"
    assert ev.gift.repeat_count == 4
    assert ev.gift.repeat_end is False
    assert ev.gift.streak_id == "98765"

    # Missing user/common fields should never crash normalizer
    partial_like = SimpleNamespace(count=15)
    like_ev = norm.normalize_tiktok_event(EventType.LIKE, partial_like)
    assert like_ev is not None
    assert like_ev.like_count == 15
    assert like_ev.username == "anonymous"
