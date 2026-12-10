"""Independent per-channel logical servo controller with bounded queues and reconciled command accounting."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

from backend.metrics import MetricsCollector
from backend.models.config import ServoChannelConfig
from backend.models.servo import (
    ChannelSnapshot,
    CommandAck,
    CommandStatus,
    PositionFeedbackLevel,
    QueuePolicy,
    ServoCommand,
)
from backend.safety.controller import SafetyController

logger = logging.getLogger("livepulse.servo.channel")

DispatchFunc = Callable[[ServoCommand], Awaitable[CommandAck]]
CommandEventCallback = Callable[[ServoCommand, CommandStatus, Optional[CommandAck], str], None]
DisconnectNotifyCallback = Callable[[str], None]


@dataclass
class EnqueueOutcome:
    accepted: bool
    status: CommandStatus
    reason: str
    coalesced: bool = False
    replaced_command_id: Optional[str] = None


class ServoChannelController:
    """
    Independent logical controller for one servo channel (1..8).

    Runs its own asyncio worker task so activity, holds, or errors on one servo
    do not block the other seven servo channels or the event listener.
    Every admitted command transitions cleanly to exactly one terminal outcome.
    """

    def __init__(
        self,
        config: ServoChannelConfig,
        safety: SafetyController,
        dispatch_fn: DispatchFunc,
        metrics: MetricsCollector,
        on_command_update: Optional[CommandEventCallback] = None,
        on_transport_disconnect: Optional[DisconnectNotifyCallback] = None,
    ) -> None:
        self.config = config
        self.safety = safety
        self._dispatch_fn = dispatch_fn
        self.metrics = metrics
        self._on_command_update = on_command_update
        self._on_transport_disconnect = on_transport_disconnect

        self._queue: deque[ServoCommand] = deque()
        self._wake_event = asyncio.Event()
        self._cancel_hold_event = asyncio.Event()
        self._worker_task: Optional[asyncio.Task[None]] = None
        self._running = False

        # Observable channel state
        self.requested_angle: Optional[float] = None
        self.acknowledged_angle: Optional[float] = None
        self.physically_verified_angle: Optional[float] = None
        self.feedback_level: PositionFeedbackLevel = PositionFeedbackLevel.UNKNOWN
        self.simulated_device: bool = False
        self.current_command_id: Optional[str] = None
        self.current_command_status: Optional[CommandStatus] = None
        self.last_command_timestamp: Optional[float] = None
        self.connection_status: str = "disconnected"
        self.error_state: Optional[str] = None

        self.commands_dispatched: int = 0
        self.commands_acknowledged: int = 0
        self.commands_failed: int = 0
        self.commands_execution_unknown: int = 0
        self.commands_dropped: int = 0
        self.commands_replaced: int = 0
        self.commands_coalesced: int = 0
        self.commands_cancelled: int = 0

    @property
    def channel(self) -> int:
        return self.config.channel

    @property
    def queue_depth(self) -> int:
        return len(self._queue)

    def update_config(self, config: ServoChannelConfig) -> None:
        self.config = config
        while len(self._queue) > self.config.max_queue_size:
            dropped = self._queue.pop()
            self.commands_cancelled += 1
            self.metrics.commands_cancelled += 1
            self._emit(dropped, CommandStatus.CANCELLED, None, "Cancelled: queue resized below pending depth")

    def set_dispatch_fn(self, dispatch_fn: DispatchFunc) -> None:
        self._dispatch_fn = dispatch_fn

    def set_connection_status(self, status: str, simulated: bool = False) -> None:
        self.connection_status = status
        self.simulated_device = simulated
        if status == "connected":
            self.error_state = None

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._worker_task = asyncio.create_task(
            self._worker_loop(), name=f"servo-ch-{self.channel}"
        )

    async def stop(self) -> None:
        self._running = False
        self.clear_queue("Channel controller shutting down")
        self._wake_event.set()
        self._cancel_hold_event.set()
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
            self._worker_task = None

    def clear_queue(self, reason: str = "Cleared") -> int:
        count = 0
        while self._queue:
            cmd = self._queue.popleft()
            count += 1
            self.commands_cancelled += 1
            self.metrics.commands_cancelled += 1
            self._emit(cmd, CommandStatus.CANCELLED, None, reason)
        self._cancel_hold_event.set()
        return count

    def enqueue(self, command: ServoCommand) -> EnqueueOutcome:
        """
        Non-blocking enqueue enforcing safety validation, bounded queue size,
        and the configured queue policy (FIFO, DROP_NEWEST, REPLACE_PENDING, COALESCE).
        """
        check = self.safety.validate_command(
            command,
            check_cooldown=not command.is_manual,
            check_rate_limit=not command.is_safe_reset,
        )
        if not check.allowed:
            status = (
                CommandStatus.EXPIRED
                if check.code in ("command_expired", "stale_pre_reconnect_command")
                else CommandStatus.REJECTED
            )
            if status == CommandStatus.EXPIRED:
                self.metrics.commands_expired += 1
            else:
                self.metrics.commands_rejected_safety += 1
            self._emit(command, status, None, check.reason or "Rejected by safety controller")
            return EnqueueOutcome(accepted=False, status=status, reason=check.reason or "Rejected")

        policy = self.config.queue_policy
        max_size = self.config.max_queue_size

        if policy == QueuePolicy.COALESCE and self._queue and not command.is_safe_reset:
            tail = self._queue[-1]
            if not tail.is_safe_reset and not tail.is_return_step:
                tail.target_angle = command.target_angle
                tail.movement_duration_ms = command.movement_duration_ms
                tail.hold_duration_ms = command.hold_duration_ms
                tail.return_angle = command.return_angle
                tail.expires_at = max(tail.expires_at, command.expires_at)
                tail.rule_id = command.rule_id or tail.rule_id
                tail.rule_name = command.rule_name or tail.rule_name
                self.commands_coalesced += 1
                self.metrics.commands_coalesced += 1
                self._emit(
                    command,
                    CommandStatus.COALESCED,
                    None,
                    f"Coalesced into pending command {tail.command_id}",
                )
                self._wake_event.set()
                return EnqueueOutcome(
                    accepted=True,
                    status=CommandStatus.COALESCED,
                    reason=f"Coalesced with pending command {tail.command_id}",
                    coalesced=True,
                )

        if policy == QueuePolicy.REPLACE_PENDING and self._queue and not command.is_safe_reset:
            replaced = self._queue.pop()
            self.commands_replaced += 1
            self.commands_dropped += 1
            self.metrics.commands_replaced += 1
            self._emit(
                replaced,
                CommandStatus.REPLACED,
                None,
                f"Replaced by newer command {command.command_id}",
            )
            self._queue.append(command)
            self._emit(command, CommandStatus.QUEUED, None, "Queued (replaced pending)")
            self._wake_event.set()
            return EnqueueOutcome(
                accepted=True,
                status=CommandStatus.QUEUED,
                reason="Replaced pending command",
                replaced_command_id=replaced.command_id,
            )

        if len(self._queue) >= max_size:
            self.commands_dropped += 1
            self.metrics.commands_dropped_queue += 1
            reason = f"Dropped: channel {self.channel} queue full ({max_size}) under {policy.value} policy"
            self._emit(command, CommandStatus.DROPPED, None, reason)
            return EnqueueOutcome(accepted=False, status=CommandStatus.DROPPED, reason=reason)

        self._queue.append(command)
        self._emit(command, CommandStatus.QUEUED, None, "Queued")
        self._wake_event.set()
        return EnqueueOutcome(accepted=True, status=CommandStatus.QUEUED, reason="Queued")

    async def _worker_loop(self) -> None:
        while self._running:
            if not self._queue:
                self._wake_event.clear()
                await self._wake_event.wait()
                continue

            command = self._queue.popleft()
            await self._execute_command(command)

    async def _execute_command(self, command: ServoCommand) -> None:
        self.metrics.commands_in_flight += 1
        in_flight_released = False
        terminal_recorded = False
        dispatched_to_wire = False

        def _release_in_flight() -> None:
            nonlocal in_flight_released
            if not in_flight_released:
                self.metrics.commands_in_flight = max(0, self.metrics.commands_in_flight - 1)
                in_flight_released = True

        try:
            queue_wait_ms = (time.perf_counter() - command.created_monotonic) * 1000.0
            self.metrics.queue_wait_ms.record(queue_wait_ms)

            pre_check = self.safety.validate_command(
                command,
                check_cooldown=False,
                check_rate_limit=False,
            )
            if not pre_check.allowed:
                status = (
                    CommandStatus.EXPIRED
                    if pre_check.code in ("command_expired", "stale_pre_reconnect_command")
                    else CommandStatus.REJECTED
                )
                if status == CommandStatus.EXPIRED:
                    self.metrics.commands_expired += 1
                else:
                    self.metrics.commands_rejected_safety += 1
                terminal_recorded = True
                _release_in_flight()
                self._emit(command, status, None, pre_check.reason or "Rejected before dispatch")
                return

            remaining_ttl = max(0.05, command.expires_at - time.time())
            slot_res = await self.safety.acquire_motion_slot(command, timeout_s=remaining_ttl)
            if not slot_res.allowed:
                status = (
                    CommandStatus.EXPIRED
                    if slot_res.code == "command_expired"
                    else CommandStatus.REJECTED
                )
                if status == CommandStatus.EXPIRED:
                    self.metrics.commands_expired += 1
                else:
                    self.metrics.commands_rejected_safety += 1
                terminal_recorded = True
                _release_in_flight()
                self._emit(command, status, None, slot_res.reason or "Motion slot denied")
                return

            self.safety.record_dispatch(command)
            self.requested_angle = command.target_angle
            if self.feedback_level == PositionFeedbackLevel.UNKNOWN:
                self.feedback_level = PositionFeedbackLevel.REQUESTED_ONLY
            self.current_command_id = command.command_id
            self.current_command_status = CommandStatus.DISPATCHED
            self.last_command_timestamp = time.time()
            self.commands_dispatched += 1
            self.metrics.commands_dispatched += 1
            self._emit(command, CommandStatus.DISPATCHED, None, "Dispatched to transport")

            dispatch_start = time.perf_counter()
            dispatched_to_wire = True
            ack = await self._dispatch_fn(command)
            dispatch_elapsed_ms = (time.perf_counter() - dispatch_start) * 1000.0
            self.metrics.dispatch_ms.record(dispatch_elapsed_ms)

            if ack.status in ("accepted", "completed", "duplicate"):
                self.commands_acknowledged += 1
                self.metrics.commands_acknowledged += 1
                terminal_recorded = True
                _release_in_flight()
                self.metrics.ack_ms.record(ack.latency_ms if ack.latency_ms > 0 else dispatch_elapsed_ms)
                self.simulated_device = ack.simulated
                self.error_state = None
                self.connection_status = "connected"

                if ack.acknowledged_angle is not None:
                    self.acknowledged_angle = ack.acknowledged_angle
                else:
                    self.acknowledged_angle = command.target_angle

                if ack.physically_verified and not ack.simulated:
                    self.physically_verified_angle = self.acknowledged_angle
                    self.feedback_level = PositionFeedbackLevel.PHYSICALLY_VERIFIED
                elif ack.simulated:
                    self.physically_verified_angle = None
                    self.feedback_level = PositionFeedbackLevel.SIMULATED_ACKNOWLEDGED
                else:
                    self.physically_verified_angle = None
                    self.feedback_level = PositionFeedbackLevel.CONTROLLER_ACKNOWLEDGED

                final_status = (
                    CommandStatus.COMPLETED
                    if ack.status == "completed"
                    else CommandStatus.ACKNOWLEDGED
                )
                self.current_command_status = final_status
                self._emit(
                    command,
                    final_status,
                    ack,
                    ack.message or f"Acknowledged ({ack.status})",
                )
            else:
                self.commands_failed += 1
                self.metrics.commands_failed += 1
                terminal_recorded = True
                _release_in_flight()
                self.current_command_status = CommandStatus.FAILED
                self.error_state = ack.message or ack.error_code or "Device rejected command"
                self._emit(command, CommandStatus.FAILED, ack, self.error_state)
                return

            # Release active movement slot before waiting in static hold position
            await self.safety.release_motion_slot(self.channel)

            if (
                command.return_angle is not None
                and not command.is_return_step
                and not command.is_safe_reset
                and abs(command.return_angle - command.target_angle) > 0.01
            ):
                if command.hold_duration_ms > 0:
                    self._cancel_hold_event.clear()
                    try:
                        await asyncio.wait_for(
                            self._cancel_hold_event.wait(),
                            timeout=command.hold_duration_ms / 1000.0,
                        )
                        return
                    except asyncio.TimeoutError:
                        pass

                if self._running and not self.safety.emergency_stopped and not self._queue:
                    return_cmd = ServoCommand(
                        channel=self.channel,
                        target_angle=command.return_angle,
                        movement_duration_ms=command.movement_duration_ms,
                        hold_duration_ms=0,
                        return_angle=None,
                        expires_at=time.time() + max(2.0, command.movement_duration_ms / 1000.0 + 1.5),
                        rule_id=command.rule_id,
                        rule_name=command.rule_name,
                        event_id=command.event_id,
                        source_mode=command.source_mode,
                        is_return_step=True,
                        estimated_current_ma=command.estimated_current_ma,
                    )
                    self.metrics.commands_created += 1
                    await self._execute_command(return_cmd)
        except asyncio.CancelledError:
            if not terminal_recorded:
                terminal_recorded = True
                _release_in_flight()
                if dispatched_to_wire:
                    self.commands_execution_unknown += 1
                    self.metrics.commands_execution_unknown += 1
                    self.current_command_status = CommandStatus.EXECUTION_UNKNOWN
                    self._emit(
                        command,
                        CommandStatus.EXECUTION_UNKNOWN,
                        None,
                        "Cancelled while awaiting device acknowledgement — execution status unknown",
                    )
                else:
                    self.commands_cancelled += 1
                    self.metrics.commands_cancelled += 1
                    self._emit(
                        command,
                        CommandStatus.CANCELLED,
                        None,
                        "Cancelled before dispatch during channel shutdown",
                    )
            raise
        except Exception as exc:
            outcome_unknown = bool(getattr(exc, "outcome_unknown", False))
            disconnected = bool(getattr(exc, "disconnected", False))
            msg = str(exc).strip() or type(exc).__name__

            if not terminal_recorded:
                if outcome_unknown:
                    self.commands_execution_unknown += 1
                    self.metrics.commands_execution_unknown += 1
                    self.current_command_status = CommandStatus.EXECUTION_UNKNOWN
                    self.error_state = msg
                    terminal_recorded = True
                    _release_in_flight()
                    logger.warning("Servo ch %d execution status UNKNOWN: %s", self.channel, msg)
                    self._emit(command, CommandStatus.EXECUTION_UNKNOWN, None, msg)
                else:
                    self.commands_failed += 1
                    self.metrics.commands_failed += 1
                    self.current_command_status = CommandStatus.FAILED
                    self.error_state = msg
                    terminal_recorded = True
                    _release_in_flight()
                    logger.error("Servo ch %d dispatch error: %s", self.channel, msg)
                    self._emit(command, CommandStatus.FAILED, None, msg)

            if disconnected and self._on_transport_disconnect:
                try:
                    self._on_transport_disconnect(msg)
                except Exception:
                    pass
        finally:
            _release_in_flight()
            await self.safety.release_motion_slot(self.channel)

    def _emit(
        self,
        command: ServoCommand,
        status: CommandStatus,
        ack: Optional[CommandAck],
        message: str,
    ) -> None:
        if self._on_command_update:
            try:
                self._on_command_update(command, status, ack, message)
            except Exception as exc:
                logger.debug("Command callback error on ch %d: %s", self.channel, exc)

    def snapshot(self) -> ChannelSnapshot:
        cd_rem = self.safety.cooldown_remaining_ms(self.channel)
        return ChannelSnapshot(
            channel=self.channel,
            label=self.config.label,
            requested_angle=self.requested_angle,
            acknowledged_angle=self.acknowledged_angle,
            physically_verified_angle=self.physically_verified_angle,
            feedback_level=self.feedback_level,
            simulated_device=self.simulated_device,
            current_command_id=self.current_command_id,
            current_command_status=self.current_command_status,
            queue_depth=len(self._queue),
            max_queue_size=self.config.max_queue_size,
            queue_policy=self.config.queue_policy,
            cooldown_remaining_ms=cd_rem,
            in_cooldown=cd_rem > 0,
            last_command_timestamp=self.last_command_timestamp,
            connection_status=self.connection_status,
            error_state=self.error_state,
            min_angle=self.config.min_angle,
            max_angle=self.config.max_angle,
            safe_angle=self.config.safe_angle,
            commands_dispatched=self.commands_dispatched,
            commands_acknowledged=self.commands_acknowledged,
            commands_failed=self.commands_failed,
            commands_execution_unknown=self.commands_execution_unknown,
            commands_dropped=self.commands_dropped,
            commands_replaced=self.commands_replaced,
            commands_coalesced=self.commands_coalesced,
            commands_cancelled=self.commands_cancelled,
        )
