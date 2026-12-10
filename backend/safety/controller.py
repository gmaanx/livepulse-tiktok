"""Safety-critical validation, rate limiting, power-budgeting, and emergency stop controller."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from backend.models.config import AppConfig, SafetyConfig, ServoChannelConfig
from backend.models.servo import ServoCommand

logger = logging.getLogger("livepulse.safety")


@dataclass
class SafetyCheckResult:
    allowed: bool
    reason: Optional[str] = None
    code: Optional[str] = None


class SafetyController:
    """
    Enforces hardware safety boundaries before any servo command reaches a network transport.

    Note: Software safety guards are necessary but NOT sufficient for physical actuators.
    Microcontroller firmware MUST still implement watchdogs, hardware PWM bounds,
    current limiting, and physical E-STOP cutoff switches.
    """

    def __init__(self, config: AppConfig) -> None:
        self._safety: SafetyConfig = config.safety
        self._servo_map: dict[int, ServoChannelConfig] = config.servo_map()

        self._emergency_stopped: bool = False
        self._emergency_stop_reason: Optional[str] = None
        self._emergency_stop_at: Optional[float] = None

        self._device_connected: bool = False
        self._last_reconnect_epoch: float = 0.0

        # Sliding 1-second command frequency windows (monotonic timestamps)
        self._global_cmd_times: deque[float] = deque()
        self._channel_cmd_times: dict[int, deque[float]] = {ch: deque() for ch in range(1, 9)}
        self._channel_last_accepted: dict[int, float] = {}

        # Simultaneous movement & power budget tracking with FIFO fairness queue
        self._motion_cond = asyncio.Condition()
        self._active_servos: dict[int, int] = {}  # channel -> estimated_current_ma
        self._wait_order: deque[int] = deque()

    def update_config(self, config: AppConfig) -> None:
        self._safety = config.safety
        self._servo_map = config.servo_map()

    @property
    def emergency_stopped(self) -> bool:
        return self._emergency_stopped

    @property
    def emergency_stop_reason(self) -> Optional[str]:
        return self._emergency_stop_reason

    @property
    def device_connected(self) -> bool:
        return self._device_connected

    @property
    def active_moving_channels(self) -> list[int]:
        return sorted(self._active_servos.keys())

    @property
    def active_power_ma(self) -> int:
        return sum(self._active_servos.values())

    def set_device_connected(self, connected: bool) -> None:
        was_connected = self._device_connected
        self._device_connected = connected
        if connected and not was_connected:
            self.mark_device_reconnected("device reconnected")

    def mark_device_reconnected(self, reason: str = "device reconnected") -> None:
        """Advance the stale replay boundary so pre-disconnect / pre-reboot commands never replay."""
        self._last_reconnect_epoch = time.time()
        logger.info(
            "Stale replay boundary advanced to %.3f (%s)",
            self._last_reconnect_epoch,
            reason,
        )

    async def trigger_emergency_stop(self, reason: str = "Operator triggered emergency stop") -> None:
        self._emergency_stopped = True
        self._emergency_stop_reason = reason
        self._emergency_stop_at = time.time()
        logger.warning("EMERGENCY STOP ACTIVATED: %s", reason)
        async with self._motion_cond:
            self._motion_cond.notify_all()

    async def reset_emergency_stop(self) -> None:
        self._emergency_stopped = False
        self._emergency_stop_reason = None
        self._emergency_stop_at = None
        logger.info("Emergency stop cleared by manual reset")
        async with self._motion_cond:
            self._motion_cond.notify_all()

    def validate_command(
        self,
        command: ServoCommand,
        *,
        now_epoch: Optional[float] = None,
        now_mono: Optional[float] = None,
        check_cooldown: bool = True,
        check_rate_limit: bool = True,
    ) -> SafetyCheckResult:
        """Validate a ServoCommand against all static and dynamic safety invariants."""
        epoch = time.time() if now_epoch is None else now_epoch
        mono = time.monotonic() if now_mono is None else now_mono

        # 1. Emergency stop gate
        if self._emergency_stopped and not command.is_safe_reset:
            return SafetyCheckResult(
                allowed=False,
                code="emergency_stop_active",
                reason=f"Emergency stop is active: {self._emergency_stop_reason or 'manual stop'}",
            )

        # 2. Stale command expiration check
        if command.is_expired(epoch):
            return SafetyCheckResult(
                allowed=False,
                code="command_expired",
                reason=f"Command {command.command_id} expired before execution",
            )

        # 3. Never replay stale commands created before a device reconnection
        if (
            not self._safety.allow_stale_replay_on_reconnect
            and self._last_reconnect_epoch > 0
            and not command.is_safe_reset
            and command.created_at < (self._last_reconnect_epoch - 0.001)
        ):
            return SafetyCheckResult(
                allowed=False,
                code="stale_pre_reconnect_command",
                reason="Rejected stale command created before device reconnection",
            )

        # 4. Channel existence and angle bounds (global + per-channel)
        ch_cfg = self._servo_map.get(command.channel)
        if ch_cfg is None:
            return SafetyCheckResult(
                allowed=False,
                code="invalid_channel",
                reason=f"Servo channel {command.channel} is out of valid range 1..8",
            )

        min_allowed = max(self._safety.global_min_angle, ch_cfg.min_angle)
        max_allowed = min(self._safety.global_max_angle, ch_cfg.max_angle)
        if not (min_allowed <= command.target_angle <= max_allowed):
            return SafetyCheckResult(
                allowed=False,
                code="angle_out_of_bounds",
                reason=(
                    f"Channel {command.channel} angle {command.target_angle} outside safe bounds "
                    f"[{min_allowed}, {max_allowed}]"
                ),
            )

        if command.return_angle is not None and not (min_allowed <= command.return_angle <= max_allowed):
            return SafetyCheckResult(
                allowed=False,
                code="return_angle_out_of_bounds",
                reason=(
                    f"Channel {command.channel} return_angle {command.return_angle} outside safe bounds "
                    f"[{min_allowed}, {max_allowed}]"
                ),
            )

        # 5. Movement duration limits
        if not (
            self._safety.min_movement_duration_ms
            <= command.movement_duration_ms
            <= self._safety.max_movement_duration_ms
        ):
            return SafetyCheckResult(
                allowed=False,
                code="duration_out_of_bounds",
                reason=(
                    f"Movement duration {command.movement_duration_ms}ms outside safe limits "
                    f"[{self._safety.min_movement_duration_ms}, {self._safety.max_movement_duration_ms}]ms"
                ),
            )

        # 6. Per-servo cooldown (bypassed for return-to-neutral and manual safe reset)
        if check_cooldown and not command.is_return_step and not command.is_safe_reset:
            effective_cd_ms = max(self._safety.default_cooldown_ms, ch_cfg.cooldown_ms)
            last_ts = self._channel_last_accepted.get(command.channel)
            if last_ts is not None and effective_cd_ms > 0:
                elapsed_ms = (mono - last_ts) * 1000.0
                if elapsed_ms < effective_cd_ms:
                    remaining = int(effective_cd_ms - elapsed_ms)
                    return SafetyCheckResult(
                        allowed=False,
                        code="channel_cooldown_active",
                        reason=f"Channel {command.channel} cooldown active ({remaining}ms remaining)",
                    )

        # 7. Command frequency caps (per-servo & global 1-second sliding windows)
        if check_rate_limit and not command.is_safe_reset and not command.is_return_step:
            cutoff = mono - 1.0
            while self._global_cmd_times and self._global_cmd_times[0] < cutoff:
                self._global_cmd_times.popleft()
            if len(self._global_cmd_times) >= self._safety.max_commands_per_second_global:
                return SafetyCheckResult(
                    allowed=False,
                    code="global_rate_limit_exceeded",
                    reason=f"Global command rate cap ({self._safety.max_commands_per_second_global}/s) reached",
                )

            ch_win = self._channel_cmd_times[command.channel]
            while ch_win and ch_win[0] < cutoff:
                ch_win.popleft()
            if len(ch_win) >= self._safety.max_commands_per_second_per_servo:
                return SafetyCheckResult(
                    allowed=False,
                    code="channel_rate_limit_exceeded",
                    reason=(
                        f"Channel {command.channel} rate cap "
                        f"({self._safety.max_commands_per_second_per_servo}/s) reached"
                    ),
                )

        return SafetyCheckResult(allowed=True)

    def record_dispatch(self, command: ServoCommand, *, now_mono: Optional[float] = None) -> None:
        mono = time.monotonic() if now_mono is None else now_mono
        if not command.is_safe_reset and not command.is_return_step:
            self._channel_last_accepted[command.channel] = mono
            self._global_cmd_times.append(mono)
            self._channel_cmd_times[command.channel].append(mono)

    def cooldown_remaining_ms(self, channel: int, *, now_mono: Optional[float] = None) -> int:
        mono = time.monotonic() if now_mono is None else now_mono
        ch_cfg = self._servo_map.get(channel)
        if ch_cfg is None:
            return 0
        effective_cd_ms = max(self._safety.default_cooldown_ms, ch_cfg.cooldown_ms)
        last_ts = self._channel_last_accepted.get(channel)
        if last_ts is None or effective_cd_ms <= 0:
            return 0
        rem = effective_cd_ms - ((mono - last_ts) * 1000.0)
        return max(0, int(rem))

    async def acquire_motion_slot(
        self,
        command: ServoCommand,
        *,
        timeout_s: float = 2.0,
    ) -> SafetyCheckResult:
        """
        Acquire simultaneous movement & power-budget slot without starving other channels.
        Aborts immediately if E-STOP activates or command expires while waiting.
        """
        ch_cfg = self._servo_map.get(command.channel)
        current_ma = ch_cfg.estimated_current_ma if ch_cfg else command.estimated_current_ma
        deadline = time.monotonic() + max(0.05, timeout_s)

        async with self._motion_cond:
            waiter_id = id(command)
            self._wait_order.append(waiter_id)
            try:
                while True:
                    if self._emergency_stopped and not command.is_safe_reset:
                        return SafetyCheckResult(
                            allowed=False,
                            code="emergency_stop_active",
                            reason="Emergency stop activated while waiting for motion slot",
                        )
                    if command.is_expired():
                        return SafetyCheckResult(
                            allowed=False,
                            code="command_expired",
                            reason="Command expired while waiting for simultaneous motion / power budget slot",
                        )

                    # If single servo's current exceeds entire configured power budget, reject immediately
                    if self._safety.power_budget_enabled and current_ma > self._safety.max_power_budget_ma:
                        return SafetyCheckResult(
                            allowed=False,
                            code="power_budget_exceeded",
                            reason=(
                                f"Channel {command.channel} estimated current ({current_ma}mA) exceeds "
                                f"configured max_power_budget_ma ({self._safety.max_power_budget_ma}mA)"
                            ),
                        )

                    already_active = command.channel in self._active_servos
                    active_count = len(self._active_servos)
                    projected_count = active_count if already_active else (active_count + 1)
                    projected_power = self.active_power_ma + (0 if already_active else current_ma)

                    within_concurrency = projected_count <= self._safety.max_simultaneous_moving_servos
                    within_power = (
                        (not self._safety.power_budget_enabled)
                        or (projected_power <= self._safety.max_power_budget_ma)
                        or (active_count == 0 and current_ma <= self._safety.max_power_budget_ma)
                    )
                    # FIFO fairness: head of wait queue gets priority whenever slots open up
                    is_fair_turn = (not self._wait_order) or (self._wait_order[0] == waiter_id) or already_active

                    if within_concurrency and within_power and is_fair_turn:
                        self._active_servos[command.channel] = current_ma
                        return SafetyCheckResult(allowed=True)

                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return SafetyCheckResult(
                            allowed=False,
                            code="motion_slot_timeout",
                            reason=(
                                f"Timed out waiting for simultaneous motion/power slot "
                                f"(active={active_count}/{self._safety.max_simultaneous_moving_servos}, "
                                f"power={self.active_power_ma}/{self._safety.max_power_budget_ma}mA)"
                            ),
                        )
                    try:
                        await asyncio.wait_for(self._motion_cond.wait(), timeout=min(remaining, 0.15))
                    except asyncio.TimeoutError:
                        continue
            finally:
                try:
                    self._wait_order.remove(waiter_id)
                except ValueError:
                    pass
                self._motion_cond.notify_all()

    async def release_motion_slot(self, channel: int) -> None:
        async with self._motion_cond:
            if channel in self._active_servos:
                del self._active_servos[channel]
                self._motion_cond.notify_all()

    def status_snapshot(self) -> dict[str, object]:
        return {
            "emergency_stopped": self._emergency_stopped,
            "emergency_stop_reason": self._emergency_stop_reason,
            "emergency_stop_at": self._emergency_stop_at,
            "active_moving_channels": self.active_moving_channels,
            "max_simultaneous_moving_servos": self._safety.max_simultaneous_moving_servos,
            "power_budget_enabled": self._safety.power_budget_enabled,
            "active_power_ma": self.active_power_ma,
            "max_power_budget_ma": self._safety.max_power_budget_ma,
            "allow_stale_replay_on_reconnect": False,
        }

    def reset_runtime_limits(self) -> None:
        self._global_cmd_times.clear()
        for q in self._channel_cmd_times.values():
            q.clear()
        self._channel_last_accepted.clear()
