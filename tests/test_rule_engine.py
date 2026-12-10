"""Tests for RuleEngine: priority, cooldown, multi-servo actions, hot-reload, and validation."""

from __future__ import annotations

import pytest

from backend.config_manager import ConfigManager
from backend.models.config import AppConfig
from backend.models.events import EventType, NormalizedEvent, ProcessedEvent, SourceMode
from backend.models.rules import Rule, ServoActionSpec, StreakPolicy
from backend.pipeline.rule_engine import RuleEngine


def _proc_event(event_type: EventType, qty: int = 1, comment: str | None = None) -> ProcessedEvent:
    ev = NormalizedEvent(
        dedup_key=f"k-{event_type.value}-{qty}-{comment}",
        event_type=event_type,
        source_mode=SourceMode.SIMULATION,
        like_count=qty if event_type == EventType.LIKE else 0,
        comment_text=comment,
    )
    return ProcessedEvent(
        event=ev,
        effective_quantity=qty,
        streak_total=qty,
        streak_completed=True,
        eligible_policies=[StreakPolicy.ON_COMPLETE.value, StreakPolicy.ON_INCREMENT.value, StreakPolicy.ON_THRESHOLD.value],
    )


def test_rule_priority_higher_wins_same_channel() -> None:
    low = Rule(
        id="low",
        name="Low Prio Follow",
        event_type=EventType.FOLLOW,
        target_channel=4,
        target_angle=60,
        priority=50,
        cooldown_ms=0,
    )
    high = Rule(
        id="high",
        name="High Prio Follow",
        event_type=EventType.FOLLOW,
        target_channel=4,
        target_angle=150,
        priority=200,
        cooldown_ms=0,
    )
    engine = RuleEngine([low, high])
    res = engine.evaluate(_proc_event(EventType.FOLLOW))
    assert [r.id for r in res.matched_rules] == ["high"]
    assert res.actions_planned[0][2].target_angle == 150
    assert res.skipped_reasons["low"] == "superseded_by_higher_priority_rule"


def test_rule_cooldown_and_comment_filter() -> None:
    r = Rule(
        id="c1",
        name="Comment Trigger",
        event_type=EventType.COMMENT,
        comment_contains="!go",
        target_channel=6,
        target_angle=130,
        cooldown_ms=1000,
    )
    engine = RuleEngine([r])

    # Non-matching comment
    res0 = engine.evaluate(_proc_event(EventType.COMMENT, comment="just chatting"), now=10.0)
    assert len(res0.matched_rules) == 0

    # Matching comment fires
    res1 = engine.evaluate(_proc_event(EventType.COMMENT, comment="please !go now"), now=10.0)
    assert len(res1.matched_rules) == 1

    # Immediate repeat suppressed by cooldown
    res2 = engine.evaluate(_proc_event(EventType.COMMENT, comment="!go again"), now=10.3)
    assert len(res2.matched_rules) == 0
    assert res2.skipped_reasons["c1"] == "rule_cooldown_active"

    # After cooldown expires, fires again
    res3 = engine.evaluate(_proc_event(EventType.COMMENT, comment="!go now"), now=11.1)
    assert len(res3.matched_rules) == 1


def test_multi_servo_rule_and_hot_reload() -> None:
    multi = Rule(
        id="multi",
        name="Multi Action",
        event_type=EventType.SHARE,
        actions=[
            ServoActionSpec(channel=2, target_angle=140, movement_duration_ms=300),
            ServoActionSpec(channel=7, target_angle=40, movement_duration_ms=300, delay_ms=100),
        ],
        cooldown_ms=0,
    )
    engine = RuleEngine([multi])
    res = engine.evaluate(_proc_event(EventType.SHARE))
    assert len(res.actions_planned) == 2
    assert {a.channel for _, _, a in res.actions_planned} == {2, 7}

    # Hot-reload disables rule without restart
    engine.reload([multi.model_copy(update={"enabled": False})])
    assert len(engine.evaluate(_proc_event(EventType.SHARE)).matched_rules) == 0


def test_rule_validation_rejects_unsafe_angles_and_invalid_config() -> None:
    cm = ConfigManager()
    unsafe_rule = Rule(
        id="unsafe",
        name="Unsafe Angle",
        event_type=EventType.FOLLOW,
        target_channel=1,
        target_angle=179.0,  # exceeds default conservative max 165
        movement_duration_ms=400,
    )
    val = cm.validate_rule_against_config(unsafe_rule)
    assert val.valid is False
    assert any("target_angle" in e for e in val.errors)

    # Invalid configuration: allow_stale_replay_on_reconnect cannot be True
    with pytest.raises(ValueError):
        AppConfig.model_validate({"safety": {"allow_stale_replay_on_reconnect": True}})

    # Invalid configuration: missing servo channel
    with pytest.raises(ValueError):
        AppConfig.model_validate({"servos": [{"channel": 1}]})
