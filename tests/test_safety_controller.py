"""Tests for SafetyController: angle bounds, cooldown, rate limits, power budget, stale expiry, E-STOP."""

from __future__ import annotations

import asyncio
import time

from backend.models.config import AppConfig, SafetyConfig
from backend.models.servo import ServoCommand
from backend.safety.controller import SafetyController


def _cmd(channel: int = 1, angle: float = 120.0, dur: int = 300, ttl_s: float = 3.0) -> ServoCommand:
    now = time.time()
    return ServoCommand(
        channel=channel,
        target_angle=angle,
        movement_duration_ms=dur,
        created_at=now,
        expires_at=now + ttl_s,
    )


def test_angle_and_duration_validation() -> None:
    cfg = AppConfig()
    safety = SafetyController(cfg)

    assert safety.validate_command(_cmd(1, 90.0, 300)).allowed is True
    assert safety.validate_command(_cmd(1, 5.0, 300)).code == "angle_out_of_bounds"
    assert safety.validate_command(_cmd(1, 175.0, 300)).code == "angle_out_of_bounds"
    assert safety.validate_command(_cmd(1, 90.0, 50)).code == "duration_out_of_bounds"
    assert safety.validate_command(_cmd(1, 90.0, 20000)).code == "duration_out_of_bounds"


def test_stale_command_and_pre_reconnect_rejection() -> None:
    cfg = AppConfig()
    safety = SafetyController(cfg)

    expired_cmd = _cmd(1, 100.0, 300, ttl_s=-1.0)
    assert safety.validate_command(expired_cmd).code == "command_expired"

    # Simulate command created BEFORE a device reconnect
    old_cmd = _cmd(1, 100.0, 300, ttl_s=10.0)
    old_cmd.created_at = time.time() - 5.0
    safety.set_device_connected(False)
    safety.set_device_connected(True)
    res = safety.validate_command(old_cmd)
    assert res.allowed is False
    assert res.code == "stale_pre_reconnect_command"


def test_cooldown_and_frequency_limits() -> None:
    from backend.models.config import ServoChannelConfig

    cfg = AppConfig(
        safety=SafetyConfig(
            default_cooldown_ms=300,
            max_commands_per_second_per_servo=2.0,
            max_commands_per_second_global=10.0,
        ),
        servos=[ServoChannelConfig(channel=ch, cooldown_ms=300) for ch in range(1, 9)],
    )
    safety = SafetyController(cfg)

    c1 = _cmd(1, 100.0)
    assert safety.validate_command(c1, now_mono=100.0).allowed is True
    safety.record_dispatch(c1, now_mono=100.0)

    # Blocked during cooldown (100ms elapsed < 300ms cooldown)
    res_cd = safety.validate_command(_cmd(1, 110.0), now_mono=100.1)
    assert res_cd.allowed is False and res_cd.code == "channel_cooldown_active"

    # Allowed after cooldown (400ms elapsed >= 300ms cooldown), then 3rd within 1s hits per-servo rate cap
    c2 = _cmd(1, 110.0)
    assert safety.validate_command(c2, now_mono=100.4).allowed is True
    safety.record_dispatch(c2, now_mono=100.4)

    res_rate = safety.validate_command(_cmd(1, 120.0), now_mono=100.8, check_cooldown=False)
    assert res_rate.allowed is False and res_rate.code == "channel_rate_limit_exceeded"


async def test_emergency_stop_and_simultaneous_power_budget() -> None:
    cfg = AppConfig(
        safety=SafetyConfig(
            max_simultaneous_moving_servos=2,
            power_budget_enabled=True,
            max_power_budget_ma=650,  # allows 2x 300mA = 600mA, blocks 3rd
        )
    )
    safety = SafetyController(cfg)

    r1 = await safety.acquire_motion_slot(_cmd(1), timeout_s=0.5)
    r2 = await safety.acquire_motion_slot(_cmd(2), timeout_s=0.5)
    assert r1.allowed and r2.allowed
    assert safety.active_power_ma == 600

    # 3rd concurrent servo waits and times out because limit=2 and budget=650mA
    r3 = await safety.acquire_motion_slot(_cmd(3), timeout_s=0.15)
    assert r3.allowed is False and r3.code == "motion_slot_timeout"

    # Releasing channel 1 immediately unblocks channel 3
    async def release_soon() -> None:
        await asyncio.sleep(0.05)
        await safety.release_motion_slot(1)

    asyncio.create_task(release_soon())
    r3_ok = await safety.acquire_motion_slot(_cmd(3), timeout_s=0.5)
    assert r3_ok.allowed is True

    # Trigger E-STOP blocks new commands; manual reset restores admission
    await safety.trigger_emergency_stop("Unit test E-STOP")
    assert safety.validate_command(_cmd(4)).code == "emergency_stop_active"
    await safety.reset_emergency_stop()
    assert safety.validate_command(_cmd(4)).allowed is True
