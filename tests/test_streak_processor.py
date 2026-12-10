"""Extensive tests for gift streak processing, cumulative repeats, duplicates, OOO, overlaps, and reconnects."""

from __future__ import annotations

from backend.models.config import StreakConfig
from backend.models.events import EventType, GiftMetadata, NormalizedEvent, SourceMode
from backend.models.rules import Rule, StreakPolicy
from backend.pipeline.rule_engine import RuleEngine
from backend.pipeline.streak_processor import GiftStreakProcessor


def make_gift(
    *,
    user: str = "u1",
    gift_id: str = "5655",
    gift_name: str = "Rose",
    repeat_count: int = 1,
    repeat_end: bool = False,
    streakable: bool = True,
    streak_id: str | None = "s1",
    dedup_key: str | None = None,
) -> NormalizedEvent:
    dk = dedup_key or f"{user}:{gift_id}:{streak_id}:{repeat_count}:{repeat_end}"
    return NormalizedEvent(
        dedup_key=dk,
        event_type=EventType.GIFT,
        source_mode=SourceMode.SIMULATION,
        user_id=user,
        username=user,
        gift=GiftMetadata(
            gift_id=gift_id,
            gift_name=gift_name,
            repeat_count=repeat_count,
            repeat_end=repeat_end,
            streakable=streakable,
            streaking=streakable and not repeat_end,
            streak_id=streak_id,
        ),
    )


def test_cumulative_repeat_never_double_counted() -> None:
    proc = GiftStreakProcessor()
    # Cumulative sequence 1 -> 2 -> 3 -> 5 (skip 4) -> 5 (repeat_end=True)
    p1 = proc.process(make_gift(repeat_count=1, repeat_end=False), now=1.0)
    p2 = proc.process(make_gift(repeat_count=2, repeat_end=False), now=1.1)
    p3 = proc.process(make_gift(repeat_count=3, repeat_end=False), now=1.2)
    p5 = proc.process(make_gift(repeat_count=5, repeat_end=False), now=1.3)
    pend = proc.process(make_gift(repeat_count=5, repeat_end=True), now=1.5)

    assert [p1.effective_quantity, p2.effective_quantity, p3.effective_quantity, p5.effective_quantity, pend.effective_quantity] == [1, 1, 1, 2, 0]
    assert sum(p.effective_quantity for p in (p1, p2, p3, p5, pend)) == 5
    assert pend.streak_completed is True
    assert pend.streak_total == 5
    assert StreakPolicy.ON_COMPLETE.value in pend.eligible_policies
    assert StreakPolicy.ON_INCREMENT.value not in pend.eligible_policies


def test_duplicate_events_mid_and_post_streak_suppressed() -> None:
    proc = GiftStreakProcessor()
    ev1 = make_gift(repeat_count=1, repeat_end=False, dedup_key="k1")
    r1 = proc.process(ev1, now=1.0)
    r1_dup = proc.process(ev1, now=1.05)
    assert r1.effective_quantity == 1 and not r1.is_duplicate
    assert r1_dup.is_duplicate is True and r1_dup.effective_quantity == 0

    # Same repeat_count with different dedup_key while still streaking is also a duplicate repeat
    ev1_same_cnt = make_gift(repeat_count=1, repeat_end=False, dedup_key="k1-alt")
    r1_alt = proc.process(ev1_same_cnt, now=1.1)
    assert r1_alt.is_duplicate is True and r1_alt.effective_quantity == 0

    # Complete streak at 3, then resend terminal packet with different msg_id
    r_end = proc.process(make_gift(repeat_count=3, repeat_end=True, dedup_key="k3-end"), now=1.5)
    assert r_end.streak_completed is True and r_end.streak_total == 3
    r_end_dup = proc.process(make_gift(repeat_count=3, repeat_end=True, dedup_key="k3-end-2"), now=1.6)
    assert r_end_dup.is_duplicate is True and r_end_dup.effective_quantity == 0


def test_out_of_order_events_mid_and_after_completion() -> None:
    proc = GiftStreakProcessor()
    p4 = proc.process(make_gift(repeat_count=4, repeat_end=False), now=1.0)
    assert p4.effective_quantity == 4

    # Delayed packet repeat_count=2 arrives out of order
    p2 = proc.process(make_gift(repeat_count=2, repeat_end=False), now=1.1)
    assert p2.is_out_of_order is True
    assert p2.effective_quantity == 0

    # Completion at 5 arrives, then delayed repeat_count=3 arrives afterwards
    p5 = proc.process(make_gift(repeat_count=5, repeat_end=True), now=1.2)
    assert p5.streak_completed is True and p5.effective_quantity == 1

    p3_late = proc.process(make_gift(repeat_count=3, repeat_end=False), now=1.3)
    assert p3_late.is_out_of_order is True
    assert p3_late.effective_quantity == 0


def test_overlapping_streaks_multiple_users_and_gifts() -> None:
    proc = GiftStreakProcessor()

    a_rose_1 = proc.process(make_gift(user="alice", gift_id="5655", gift_name="Rose", repeat_count=1, streak_id="a1"), now=1.0)
    b_rose_1 = proc.process(make_gift(user="bob", gift_id="5655", gift_name="Rose", repeat_count=2, streak_id="b1"), now=1.1)
    a_heart_1 = proc.process(make_gift(user="alice", gift_id="5487", gift_name="Finger Heart", repeat_count=3, streak_id="a2"), now=1.2)
    a_rose_end = proc.process(make_gift(user="alice", gift_id="5655", gift_name="Rose", repeat_count=4, repeat_end=True, streak_id="a1"), now=1.3)
    b_rose_end = proc.process(make_gift(user="bob", gift_id="5655", gift_name="Rose", repeat_count=5, repeat_end=True, streak_id="b1"), now=1.4)
    a_heart_end = proc.process(make_gift(user="alice", gift_id="5487", gift_name="Finger Heart", repeat_count=3, repeat_end=True, streak_id="a2"), now=1.5)

    assert a_rose_1.effective_quantity == 1
    assert b_rose_1.effective_quantity == 2
    assert a_heart_1.effective_quantity == 3
    assert a_rose_end.effective_quantity == 3 and a_rose_end.streak_total == 4
    assert b_rose_end.effective_quantity == 3 and b_rose_end.streak_total == 5
    assert a_heart_end.effective_quantity == 0 and a_heart_end.streak_total == 3
    assert proc.active_streak_count() == 0


def test_interrupted_streak_expiration_fires_on_complete_once() -> None:
    proc = GiftStreakProcessor(StreakConfig(expiration_seconds=2.0))
    proc.process(make_gift(repeat_count=1, repeat_end=False), now=10.0)
    proc.process(make_gift(repeat_count=4, repeat_end=False), now=10.5)

    # Not yet expired at 12.0
    assert proc.expire_stale_streaks(now=12.0) == []

    # Expired at 12.6 (2.1s silent)
    expired = proc.expire_stale_streaks(now=12.6)
    assert len(expired) == 1
    assert expired[0].streak_expired is True
    assert expired[0].streak_completed is True
    assert expired[0].streak_total == 4
    assert expired[0].eligible_policies == [StreakPolicy.ON_COMPLETE.value]
    assert proc.active_streak_count() == 0

    # Calling expire again emits nothing
    assert proc.expire_stale_streaks(now=15.0) == []


def test_reconnect_interruption_safe_behavior() -> None:
    proc = GiftStreakProcessor(StreakConfig(flush_on_disconnect=False))
    proc.process(make_gift(repeat_count=3, repeat_end=False, streak_id="pre-disc"), now=1.0)
    assert proc.active_streak_count() == 1

    # Disconnect clears unfinished streak safely without double firing
    flushed = proc.handle_connection_interruption(now=2.0)
    assert flushed == []
    assert proc.active_streak_count() == 0

    # Replayed old streak packet after reconnect is rejected
    replayed = proc.process(make_gift(repeat_count=3, repeat_end=True, streak_id="pre-disc", dedup_key="replay-1"), now=3.0)
    assert replayed.effective_quantity == 0
    assert replayed.drop_reason == "late_packet_for_completed_streak"


def test_three_streak_execution_policies_end_to_end() -> None:
    proc = GiftStreakProcessor()
    rules = [
        Rule(
            id="r-inc",
            name="On Increment",
            event_type=EventType.GIFT,
            gift_id="5655",
            streak_policy=StreakPolicy.ON_INCREMENT,
            quantity_threshold=1,
            target_channel=1,
            target_angle=120,
            cooldown_ms=0,
            priority=100,
        ),
        Rule(
            id="r-thresh",
            name="On Threshold 3",
            event_type=EventType.GIFT,
            gift_id="5655",
            streak_policy=StreakPolicy.ON_THRESHOLD,
            quantity_threshold=3,
            target_channel=2,
            target_angle=130,
            cooldown_ms=0,
            priority=100,
        ),
        Rule(
            id="r-comp",
            name="On Complete",
            event_type=EventType.GIFT,
            gift_id="5655",
            streak_policy=StreakPolicy.ON_COMPLETE,
            quantity_threshold=1,
            target_channel=3,
            target_angle=140,
            cooldown_ms=0,
            priority=100,
        ),
    ]
    engine = RuleEngine(rules, streak_processor=proc)

    counts = {"r-inc": 0, "r-thresh": 0, "r-comp": 0}
    sequence = [
        make_gift(repeat_count=1, repeat_end=False),
        make_gift(repeat_count=2, repeat_end=False),
        make_gift(repeat_count=3, repeat_end=False),
        make_gift(repeat_count=4, repeat_end=False),
        make_gift(repeat_count=5, repeat_end=False),
        make_gift(repeat_count=5, repeat_end=True),
    ]
    for i, ev in enumerate(sequence):
        pe = proc.process(ev, now=1.0 + i * 0.1)
        res = engine.evaluate(pe, now=1.0 + i * 0.1)
        for r in res.matched_rules:
            counts[r.id] += 1

    assert counts["r-inc"] == 5       # Fired once per confirmed increment (1..5), NOT on terminal 5
    assert counts["r-thresh"] == 1    # Fired ONCE when crossing 3, NOT again at 4 or 5
    assert counts["r-comp"] == 1      # Fired ONCE on completion
