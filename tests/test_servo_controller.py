"""Tests for EightServoManager: independent 8-channel concurrency, 4 queue policies, overflow, and feedback levels."""

from __future__ import annotations

import asyncio
import time

from backend.metrics import MetricsCollector
from backend.models.config import AppConfig, SafetyConfig, ServoChannelConfig
from backend.models.servo import CommandAck, PositionFeedbackLevel, QueuePolicy, ServoCommand
from backend.safety.controller import SafetyController
from backend.servo.manager import EightServoManager


def _make_config(
    *,
    policy: QueuePolicy = QueuePolicy.FIFO,
    max_queue: int = 8,
    max_simultaneous: int = 8,
    cooldown_ms: int = 0,
) -> AppConfig:
    servos = [
        ServoChannelConfig(
            channel=ch,
            label=f"Ch {ch}",
            cooldown_ms=cooldown_ms,
            max_queue_size=max_queue,
            queue_policy=policy,
        )
        for ch in range(1, 9)
    ]
    return AppConfig(
        safety=SafetyConfig(
            default_cooldown_ms=cooldown_ms,
            max_commands_per_second_per_servo=50.0,
            max_commands_per_second_global=200.0,
            max_simultaneous_moving_servos=max_simultaneous,
            power_budget_enabled=False,
        ),
        servos=servos,
    )


async def test_all_eight_channels_independent_non_blocking() -> None:
    cfg = _make_config(max_simultaneous=8)
    safety = SafetyController(cfg)
    safety.set_device_connected(True)
    metrics = MetricsCollector()

    completion_order: list[int] = []

    async def slow_ch1_dispatch(cmd: ServoCommand) -> CommandAck:
        # Channel 1 takes 250ms; channels 2..8 take 5ms — channels 2..8 MUST finish before ch 1!
        await asyncio.sleep(0.25 if cmd.channel == 1 else 0.005)
        completion_order.append(cmd.channel)
        return CommandAck(
            command_id=cmd.command_id,
            channel=cmd.channel,
            status="completed",
            acknowledged_angle=cmd.target_angle,
            physically_verified=False,
            simulated=True,
        )

    mgr = EightServoManager(cfg, safety, slow_ch1_dispatch, metrics)
    await mgr.start()
    try:
        for ch in range(1, 9):
            cmd = ServoCommand(channel=ch, target_angle=40.0 + ch * 10, movement_duration_ms=200)
            res = mgr.submit(cmd)
            assert res.accepted is True

        assert await mgr.wait_idle(timeout_s=3.0)
        assert set(completion_order) == set(range(1, 9))
        # Channel 1 must complete AFTER fast channels (proving channel 1 did not block 2..8)
        assert completion_order[-1] == 1

        snaps = mgr.snapshots()
        assert len(snaps) == 8
        for s in snaps:
            assert s.acknowledged_angle == 40.0 + s.channel * 10
            assert s.feedback_level == PositionFeedbackLevel.SIMULATED_ACKNOWLEDGED
            assert s.physically_verified_angle is None
    finally:
        await mgr.stop()


async def test_queue_policies_fifo_drop_replace_coalesce() -> None:
    gate = asyncio.Event()
    executed: dict[int, list[float]] = {ch: [] for ch in range(1, 9)}

    async def gated_dispatch(cmd: ServoCommand) -> CommandAck:
        if not gate.is_set():
            await gate.wait()
        executed[cmd.channel].append(cmd.target_angle)
        return CommandAck(
            command_id=cmd.command_id,
            channel=cmd.channel,
            status="completed",
            acknowledged_angle=cmd.target_angle,
            physically_verified=cmd.channel == 4,
            simulated=cmd.channel != 4,
        )

    servos = [
        ServoChannelConfig(channel=1, max_queue_size=2, queue_policy=QueuePolicy.FIFO, cooldown_ms=0),
        ServoChannelConfig(channel=2, max_queue_size=1, queue_policy=QueuePolicy.DROP_NEWEST, cooldown_ms=0),
        ServoChannelConfig(channel=3, max_queue_size=4, queue_policy=QueuePolicy.REPLACE_PENDING, cooldown_ms=0),
        ServoChannelConfig(channel=4, max_queue_size=4, queue_policy=QueuePolicy.COALESCE, cooldown_ms=0),
        *[ServoChannelConfig(channel=ch, cooldown_ms=0) for ch in range(5, 9)],
    ]
    cfg = AppConfig(
        safety=SafetyConfig(
            default_cooldown_ms=0,
            max_commands_per_second_per_servo=50.0,
            max_commands_per_second_global=200.0,
            max_simultaneous_moving_servos=8,
            power_budget_enabled=False,
        ),
        servos=servos,
    )
    safety = SafetyController(cfg)
    safety.set_device_connected(True)
    mgr = EightServoManager(cfg, safety, gated_dispatch, MetricsCollector())
    await mgr.start()
    try:
        # Hold worker on each channel with an initial in-flight command
        for ch in (1, 2, 3, 4):
            mgr.submit(ServoCommand(channel=ch, target_angle=30.0, movement_duration_ms=200))
        await asyncio.sleep(0.05)

        # CH1 (FIFO, max 2): accept 2, reject 3rd (queue overflow)
        assert mgr.submit(ServoCommand(channel=1, target_angle=40.0, movement_duration_ms=200)).accepted
        assert mgr.submit(ServoCommand(channel=1, target_angle=50.0, movement_duration_ms=200)).accepted
        overflow = mgr.submit(ServoCommand(channel=1, target_angle=60.0, movement_duration_ms=200))
        assert overflow.accepted is False

        # CH2 (DROP_NEWEST, max 1): accept 1, drop 2nd
        assert mgr.submit(ServoCommand(channel=2, target_angle=70.0, movement_duration_ms=200)).accepted
        assert mgr.submit(ServoCommand(channel=2, target_angle=80.0, movement_duration_ms=200)).accepted is False

        # CH3 (REPLACE_PENDING): newer replaces older pending -> only 120 runs after 30
        assert mgr.submit(ServoCommand(channel=3, target_angle=100.0, movement_duration_ms=200)).accepted
        rep = mgr.submit(ServoCommand(channel=3, target_angle=120.0, movement_duration_ms=200))
        assert rep.accepted and rep.replaced_command_id is not None

        # CH4 (COALESCE): merges into pending command -> queue depth stays 1 and final angle is 155
        assert mgr.submit(ServoCommand(channel=4, target_angle=110.0, movement_duration_ms=200)).accepted
        coal = mgr.submit(ServoCommand(channel=4, target_angle=155.0, movement_duration_ms=200))
        assert coal.accepted and coal.coalesced is True
        assert mgr.get_channel(4).queue_depth == 1

        gate.set()
        assert await mgr.wait_idle(timeout_s=3.0)

        assert executed[1] == [30.0, 40.0, 50.0]
        assert executed[2] == [30.0, 70.0]
        assert executed[3] == [30.0, 120.0]
        assert executed[4] == [30.0, 155.0]
        # Verify physical feedback distinction on CH4
        snap4 = mgr.get_channel(4).snapshot()
        assert snap4.feedback_level == PositionFeedbackLevel.PHYSICALLY_VERIFIED
        assert snap4.physically_verified_angle == 155.0
    finally:
        await mgr.stop()


async def test_emergency_stop_clears_pending_queues() -> None:
    gate = asyncio.Event()

    async def slow_dispatch(cmd: ServoCommand) -> CommandAck:
        await gate.wait()
        return CommandAck(command_id=cmd.command_id, channel=cmd.channel, status="completed", simulated=True)

    cfg = _make_config()
    safety = SafetyController(cfg)
    safety.set_device_connected(True)
    mgr = EightServoManager(cfg, safety, slow_dispatch, MetricsCollector())
    await mgr.start()
    try:
        mgr.submit(ServoCommand(channel=1, target_angle=50.0, movement_duration_ms=200))
        await asyncio.sleep(0.03)
        mgr.submit(ServoCommand(channel=1, target_angle=100.0, movement_duration_ms=200))
        mgr.submit(ServoCommand(channel=1, target_angle=120.0, movement_duration_ms=200))
        assert mgr.total_queue_depth() == 2

        cleared = await mgr.emergency_stop("Safety halt test")
        assert cleared == 2
        assert mgr.total_queue_depth() == 0
        # Subsequent command rejected immediately
        blocked = mgr.submit(ServoCommand(channel=2, target_angle=90.0, movement_duration_ms=200))
        assert blocked.accepted is False
    finally:
        gate.set()
        await mgr.stop()
