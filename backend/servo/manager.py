"""Manager coordinating eight independent logical servo controllers (channels 1..8)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from backend.metrics import MetricsCollector
from backend.models.config import AppConfig
from backend.models.events import SourceMode
from backend.models.servo import ChannelSnapshot, CommandAck, CommandStatus, ServoCommand
from backend.safety.controller import SafetyController
from backend.servo.channel import (
    CommandEventCallback,
    DisconnectNotifyCallback,
    DispatchFunc,
    EnqueueOutcome,
    ServoChannelController,
)

logger = logging.getLogger("livepulse.servo.manager")


class EightServoManager:
    """Manages channels 1 through 8 independently with emergency stop and safe-position reset."""

    def __init__(
        self,
        config: AppConfig,
        safety: SafetyController,
        dispatch_fn: DispatchFunc,
        metrics: MetricsCollector,
        on_command_update: Optional[CommandEventCallback] = None,
        on_transport_disconnect: Optional[DisconnectNotifyCallback] = None,
    ) -> None:
        self._config = config
        self.safety = safety
        self.metrics = metrics
        self._dispatch_fn = dispatch_fn
        self._channels: dict[int, ServoChannelController] = {}

        for ch_cfg in config.servos:
            self._channels[ch_cfg.channel] = ServoChannelController(
                config=ch_cfg,
                safety=safety,
                dispatch_fn=dispatch_fn,
                metrics=metrics,
                on_command_update=on_command_update,
                on_transport_disconnect=on_transport_disconnect,
            )

    async def start(self) -> None:
        for ch in self._channels.values():
            await ch.start()
        logger.info("Started eight independent servo channel controllers")

    async def stop(self) -> None:
        for ch in self._channels.values():
            await ch.stop()
        logger.info("Stopped all eight servo channel controllers")

    def update_config(self, config: AppConfig) -> None:
        self._config = config
        for ch_cfg in config.servos:
            if ch_cfg.channel in self._channels:
                self._channels[ch_cfg.channel].update_config(ch_cfg)

    def set_dispatch_fn(self, dispatch_fn: DispatchFunc) -> None:
        self._dispatch_fn = dispatch_fn
        for ch in self._channels.values():
            ch.set_dispatch_fn(dispatch_fn)

    def set_connection_status(self, status: str, simulated: bool = False) -> None:
        for ch in self._channels.values():
            ch.set_connection_status(status, simulated=simulated)
        if status != "connected" and self._config.safety.clear_queues_on_disconnect:
            self.clear_all_queues("Cleared pending commands on device disconnect")

    def set_disconnect_callback(self, cb: Optional[DisconnectNotifyCallback]) -> None:
        for ch in self._channels.values():
            ch._on_transport_disconnect = cb

    def submit(self, command: ServoCommand, *, already_counted: bool = False) -> EnqueueOutcome:
        controller = self._channels.get(command.channel)
        if controller is None:
            if not already_counted:
                self.metrics.commands_created += 1
            self.metrics.commands_rejected_safety += 1
            return EnqueueOutcome(
                accepted=False,
                status=CommandStatus.REJECTED,
                reason=f"Invalid channel {command.channel}",
            )
        if not already_counted:
            self.metrics.commands_created += 1
        outcome = controller.enqueue(command)
        self.metrics.observe_queue_depth(self.total_queue_depth())
        return outcome

    def submit_manual(
        self,
        channel: int,
        target_angle: float,
        movement_duration_ms: int = 400,
        hold_duration_ms: int = 0,
        return_angle: Optional[float] = None,
    ) -> tuple[ServoCommand, EnqueueOutcome]:
        ttl_s = self._config.safety.command_ttl_ms / 1000.0
        ch_cfg = self._config.servo_map().get(channel)
        cmd = ServoCommand(
            channel=channel,
            target_angle=target_angle,
            movement_duration_ms=movement_duration_ms,
            hold_duration_ms=hold_duration_ms,
            return_angle=return_angle,
            expires_at=time.time() + ttl_s,
            source_mode=SourceMode.SIMULATION,
            rule_name="Manual Operator Test",
            is_manual=True,
            estimated_current_ma=ch_cfg.estimated_current_ma if ch_cfg else 300,
        )
        return cmd, self.submit(cmd)

    def clear_all_queues(self, reason: str = "Cleared") -> int:
        cleared = 0
        for ch in self._channels.values():
            cleared += ch.clear_queue(reason)
        return cleared

    async def emergency_stop(self, reason: str = "Emergency stop triggered") -> int:
        await self.safety.trigger_emergency_stop(reason)
        return self.clear_all_queues(f"Cancelled due to E-STOP: {reason}")

    async def reset_and_home(self, move_to_safe: Optional[bool] = None) -> list[EnqueueOutcome]:
        await self.safety.reset_emergency_stop()
        should_move = (
            self._config.safety.move_to_safe_on_reset if move_to_safe is None else move_to_safe
        )
        outcomes: list[EnqueueOutcome] = []
        if should_move and self.safety.device_connected:
            ttl_s = max(5.0, self._config.safety.command_ttl_ms / 1000.0)
            for ch_cfg in self._config.servos:
                cmd = ServoCommand(
                    channel=ch_cfg.channel,
                    target_angle=ch_cfg.safe_angle,
                    movement_duration_ms=max(400, self._config.safety.min_movement_duration_ms),
                    expires_at=time.time() + ttl_s,
                    rule_name="Safe Position Reset",
                    is_manual=True,
                    is_safe_reset=True,
                    estimated_current_ma=ch_cfg.estimated_current_ma,
                )
                outcomes.append(self.submit(cmd))
        return outcomes

    def total_queue_depth(self) -> int:
        return sum(ch.queue_depth for ch in self._channels.values())

    def snapshots(self) -> list[ChannelSnapshot]:
        return [self._channels[i].snapshot() for i in range(1, 9)]

    def get_channel(self, channel: int) -> ServoChannelController:
        return self._channels[channel]

    async def wait_idle(self, timeout_s: float = 5.0) -> bool:
        """Helper used by tests and benchmarks to wait until queues and in-flight dispatches drain."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if (
                self.total_queue_depth() == 0
                and self.metrics.commands_in_flight == 0
                and not self.safety.active_moving_channels
            ):
                return True
            await asyncio.sleep(0.01)
        return False
