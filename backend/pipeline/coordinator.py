"""Central pipeline coordinator wiring events, streaks, rules, safety, 8 servos, transports, and telemetry."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from backend.api.ws import DashboardBroadcaster
from backend.config_manager import ConfigManager
from backend.connectors.base import ConnectionState
from backend.connectors.simulator_source import SimulationEventGenerator
from backend.connectors.supervisor import ConnectionSupervisor
from backend.connectors.tiktok_connector import TikTokLiveConnector
from backend.metrics import MetricsCollector
from backend.models.config import AppConfig
from backend.models.events import EventType, NormalizedEvent, ProcessedEvent, SourceMode
from backend.models.rules import Rule, ServoActionSpec
from backend.models.servo import CommandAck, CommandStatus, ServoCommand
from backend.pipeline.normalizer import EventNormalizer
from backend.pipeline.rule_engine import RuleEngine
from backend.pipeline.streak_processor import GiftStreakProcessor
from backend.safety.controller import SafetyController
from backend.servo.manager import EightServoManager
from backend.storage.repository import SQLiteRepository
from backend.transports.base import DeviceTransport
from backend.transports.factory import create_transport

logger = logging.getLogger("livepulse.coordinator")


class PipelineCoordinator:
    """
    Coordinates the full LivePulse real-time automation pipeline:
    Event Source -> Normalizer -> Dedup & Gift Streak Processor -> Rule Engine
    -> Safety Controller -> Independent 8-Servo Queues -> Network Transport -> Microcontroller
    """

    def __init__(
        self,
        *,
        config_manager: ConfigManager,
        repository: SQLiteRepository,
        transport: Optional[DeviceTransport] = None,
        tiktok_client_factory: Any = None,
        broadcast_interval_s: float = 0.1,
    ) -> None:
        self.config_manager = config_manager
        self.repository = repository
        self.metrics = MetricsCollector()
        self.normalizer = EventNormalizer()

        cfg = config_manager.config
        self.streak_processor = GiftStreakProcessor(cfg.streak)
        self.rule_engine = RuleEngine(cfg.rules, streak_processor=self.streak_processor)
        self.safety = SafetyController(cfg)

        initial_transport = transport or create_transport(cfg.transport)

        # Map event_id -> monotonic ingest timestamp for accurate E2E software latency measurement
        self._event_ingest_mono: dict[str, float] = {}
        self._stagger_tasks: set[asyncio.Task[None]] = set()
        self._streak_sweep_task: Optional[asyncio.Task[None]] = None
        self._running = False

        self.servo_manager = EightServoManager(
            config=cfg,
            safety=self.safety,
            dispatch_fn=initial_transport.send_command,
            metrics=self.metrics,
            on_command_update=self._handle_command_update,
        )

        self.tiktok_connector = TikTokLiveConnector(
            config=cfg.tiktok,
            normalizer=self.normalizer,
            on_event=self.ingest_event,
            on_interruption=self._handle_stream_interruption,
            client_factory=tiktok_client_factory,
        )

        self.supervisor = ConnectionSupervisor(
            config=cfg,
            safety=self.safety,
            servo_manager=self.servo_manager,
            tiktok_connector=self.tiktok_connector,
            transport=initial_transport,
            on_state_change=self._notify_dashboard,
        )

        self.simulator = SimulationEventGenerator(
            normalizer=self.normalizer,
            emit_fn=self.ingest_event,
        )

        self.broadcaster = DashboardBroadcaster(
            snapshot_provider=self.full_snapshot,
            min_interval_s=broadcast_interval_s,
        )

        self.config_manager.on_change(self._on_config_changed)

    async def start(self) -> None:
        await self.repository.initialize()
        loaded = await self.config_manager.load()
        await self._apply_config(loaded)
        self._running = True
        await self.servo_manager.start()
        await self.supervisor.start()
        await self.broadcaster.start()
        self._streak_sweep_task = asyncio.create_task(
            self._streak_expiration_loop(), name="streak-expiration-sweep"
        )
        logger.info("LivePulse pipeline coordinator started")

    async def stop(self) -> None:
        logger.info("Shutting down LivePulse pipeline coordinator...")
        self._running = False

        if self._streak_sweep_task:
            self._streak_sweep_task.cancel()
            try:
                await self._streak_sweep_task
            except asyncio.CancelledError:
                pass
            self._streak_sweep_task = None

        for task in list(self._stagger_tasks):
            task.cancel()
        if self._stagger_tasks:
            await asyncio.gather(*self._stagger_tasks, return_exceptions=True)
            self._stagger_tasks.clear()

        await self.supervisor.stop()
        await self.servo_manager.stop()
        await self.broadcaster.stop()
        await self.repository.close()
        logger.info("LivePulse pipeline coordinator stopped cleanly")

    async def _on_config_changed(self, new_config: AppConfig) -> None:
        await self._apply_config(new_config)
        self._notify_dashboard()

    async def _apply_config(self, cfg: AppConfig) -> None:
        self.streak_processor.update_config(cfg.streak)
        self.rule_engine.reload(cfg.rules)
        self.safety.update_config(cfg)
        self.servo_manager.update_config(cfg)
        await self.supervisor.apply_config(cfg)

    def _notify_dashboard(self) -> None:
        self.broadcaster.mark_dirty()

    def _handle_stream_interruption(self) -> None:
        flushed = self.streak_processor.handle_connection_interruption()
        for proc in flushed:
            asyncio.create_task(self._process_evaluated_event(proc))

    async def _streak_expiration_loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(0.25)
                expired = self.streak_processor.expire_stale_streaks()
                for proc in expired:
                    await self._process_evaluated_event(proc)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("Streak expiration loop error: %s", exc)

    async def ingest_event(self, event: NormalizedEvent) -> dict[str, Any]:
        """Entry point for normalized events from TikTok LIVE or Simulation Lab."""
        norm_ms = (time.perf_counter() - event.received_at_monotonic) * 1000.0
        self.metrics.normalization_ms.record(norm_ms)
        self.metrics.events_received += 1

        # Bounded retention for latency tracking dictionary
        if len(self._event_ingest_mono) > 5000:
            oldest_key = next(iter(self._event_ingest_mono))
            self._event_ingest_mono.pop(oldest_key, None)
        self._event_ingest_mono[event.event_id] = event.received_at_monotonic

        processed = self.streak_processor.process(event)
        return await self._process_evaluated_event(processed)

    async def _process_evaluated_event(self, processed: ProcessedEvent) -> dict[str, Any]:
        ev = processed.event
        gift_id = ev.gift.gift_id if ev.gift else None
        gift_name = ev.gift.gift_name if ev.gift else None
        qty = (
            processed.streak_total
            if ev.event_type == EventType.GIFT and processed.streak_completed
            else (processed.effective_quantity if ev.event_type == EventType.GIFT else processed.effective_quantity)
        )

        if processed.is_duplicate:
            self.metrics.events_deduplicated += 1
            self._log_event(
                ev,
                quantity=qty,
                matched_rule=None,
                target_channel=None,
                command_id=None,
                command_status="duplicate",
                latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
                detail=processed.drop_reason or "Duplicate event ignored",
            )
            self._notify_dashboard()
            return {"status": "duplicate", "reason": processed.drop_reason}

        if processed.is_out_of_order or processed.drop_reason:
            self.metrics.events_dropped += 1
            self._log_event(
                ev,
                quantity=qty,
                matched_rule=None,
                target_channel=None,
                command_id=None,
                command_status="dropped",
                latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
                detail=processed.drop_reason or "Out-of-order event ignored",
            )
            self._notify_dashboard()
            return {"status": "dropped", "reason": processed.drop_reason}

        eval_res = self.rule_engine.evaluate(processed)
        self.metrics.rule_eval_ms.record(eval_res.evaluation_latency_ms)

        if not eval_res.actions_planned:
            status_label = (
                "streaking"
                if (ev.event_type == EventType.GIFT and not processed.streak_completed)
                else "unmatched"
            )
            detail_msg = (
                f"Active streak total={processed.streak_total} (+{processed.effective_quantity})"
                if status_label == "streaking"
                else (
                    "; ".join(f"{k}:{v}" for k, v in eval_res.skipped_reasons.items())
                    or "No matching enabled rule"
                )
            )
            self._log_event(
                ev,
                quantity=processed.streak_total if ev.event_type == EventType.GIFT else processed.effective_quantity,
                matched_rule=None,
                target_channel=None,
                command_id=None,
                command_status=status_label,
                latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
                detail=detail_msg,
            )
            self._notify_dashboard()
            return {"status": status_label, "matched_rules": 0}

        self.metrics.events_matched += 1
        dispatched_outcomes: list[dict[str, Any]] = []
        ttl_s = self.config_manager.config.safety.command_ttl_ms / 1000.0
        servo_map = self.config_manager.config.servo_map()

        for rule_id, rule_name, action in eval_res.actions_planned:
            ch_cfg = servo_map.get(action.channel)
            cmd = ServoCommand(
                channel=action.channel,
                target_angle=action.target_angle,
                movement_duration_ms=action.movement_duration_ms,
                hold_duration_ms=action.hold_duration_ms,
                return_angle=action.return_angle,
                expires_at=time.time() + ttl_s + (action.delay_ms / 1000.0),
                rule_id=rule_id,
                rule_name=rule_name,
                event_id=ev.event_id,
                source_mode=ev.source_mode,
                estimated_current_ma=ch_cfg.estimated_current_ma if ch_cfg else 300,
            )
            if action.delay_ms > 0:
                task = asyncio.create_task(
                    self._submit_delayed(cmd, action.delay_ms, ev, qty),
                    name=f"stagger-ch-{action.channel}",
                )
                self._stagger_tasks.add(task)
                task.add_done_callback(self._stagger_tasks.discard)
                dispatched_outcomes.append(
                    {"command_id": cmd.command_id, "channel": cmd.channel, "status": "scheduled"}
                )
            else:
                outcome = self.servo_manager.submit(cmd)
                self._log_event(
                    ev,
                    quantity=processed.streak_total if ev.event_type == EventType.GIFT else processed.effective_quantity,
                    matched_rule=rule_name,
                    target_channel=cmd.channel,
                    command_id=cmd.command_id,
                    command_status=outcome.status.value,
                    latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
                    detail=outcome.reason,
                )
                dispatched_outcomes.append(
                    {
                        "command_id": cmd.command_id,
                        "channel": cmd.channel,
                        "status": outcome.status.value,
                        "reason": outcome.reason,
                    }
                )

        self._notify_dashboard()
        return {
            "status": "matched",
            "matched_rules": len(eval_res.matched_rules),
            "commands": dispatched_outcomes,
        }

    async def _submit_delayed(
        self,
        cmd: ServoCommand,
        delay_ms: int,
        ev: NormalizedEvent,
        qty: int,
    ) -> None:
        try:
            await asyncio.sleep(delay_ms / 1000.0)
            if not self._running or self.safety.emergency_stopped:
                return
            cmd.created_monotonic = time.perf_counter()
            outcome = self.servo_manager.submit(cmd)
            self._log_event(
                ev,
                quantity=qty,
                matched_rule=cmd.rule_name,
                target_channel=cmd.channel,
                command_id=cmd.command_id,
                command_status=outcome.status.value,
                latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
                detail=f"Staggered +{delay_ms}ms: {outcome.reason}",
            )
            self._notify_dashboard()
        except asyncio.CancelledError:
            pass

    def _handle_command_update(
        self,
        command: ServoCommand,
        status: CommandStatus,
        ack: Optional[CommandAck],
        message: str,
    ) -> None:
        e2e_ms = 0.0
        if command.event_id and command.event_id in self._event_ingest_mono:
            e2e_ms = (time.perf_counter() - self._event_ingest_mono[command.event_id]) * 1000.0
            if status in (CommandStatus.ACKNOWLEDGED, CommandStatus.COMPLETED) and not command.is_return_step:
                self.metrics.e2e_ms.record(e2e_ms)
        elif status in (CommandStatus.ACKNOWLEDGED, CommandStatus.COMPLETED):
            e2e_ms = (time.perf_counter() - command.created_monotonic) * 1000.0

        self.repository.record_command_log(
            {
                "command_id": command.command_id,
                "event_id": command.event_id,
                "created_at": command.created_at,
                "expires_at": command.expires_at,
                "source_mode": command.source_mode.value,
                "channel": command.channel,
                "target_angle": command.target_angle,
                "movement_duration_ms": command.movement_duration_ms,
                "status": status.value,
                "acknowledged_angle": ack.acknowledged_angle if ack else None,
                "physically_verified": ack.physically_verified if ack else False,
                "simulated": ack.simulated if ack else self.supervisor.transport.is_simulated_device,
                "latency_ms": round(ack.latency_ms if ack else e2e_ms, 3),
                "message": message,
            }
        )
        self._notify_dashboard()

    def _log_event(
        self,
        event: NormalizedEvent,
        *,
        quantity: int,
        matched_rule: Optional[str],
        target_channel: Optional[int],
        command_id: Optional[str],
        command_status: str,
        latency_ms: float,
        detail: str,
    ) -> None:
        self.repository.record_event_log(
            {
                "event_id": event.event_id,
                "timestamp": event.timestamp,
                "source_mode": event.source_mode.value,
                "event_type": event.event_type.value,
                "username": event.username,
                "gift_id": event.gift.gift_id if event.gift else None,
                "gift_name": event.gift.gift_name if event.gift else None,
                "quantity": quantity,
                "matched_rule": matched_rule,
                "target_channel": target_channel,
                "command_id": command_id,
                "command_status": command_status,
                "latency_ms": round(latency_ms, 3),
                "detail": detail,
            }
        )

    async def emergency_stop(self, reason: str = "Operator triggered emergency stop") -> dict[str, Any]:
        cancelled_queues = await self.servo_manager.emergency_stop(reason)
        for task in list(self._stagger_tasks):
            task.cancel()
        device_notified = await self.supervisor.transport.send_emergency_stop(reason)
        self._notify_dashboard()
        return {
            "emergency_stopped": True,
            "reason": reason,
            "pending_commands_cleared": cancelled_queues,
            "device_estop_acknowledged": device_notified,
            "note": (
                "Software E-STOP blocked new commands and cleared all pending queues. "
                "Physical actuator cutoff still depends on firmware watchdog and hardware E-STOP."
            ),
        }

    async def reset_emergency_stop(self, move_to_safe: Optional[bool] = None) -> dict[str, Any]:
        outcomes = await self.servo_manager.reset_and_home(move_to_safe=move_to_safe)
        self._notify_dashboard()
        return {
            "emergency_stopped": False,
            "safe_reset_commands_submitted": len(outcomes),
        }

    def dry_run_rule(self, rule: Rule, sample_payload: dict[str, Any]) -> dict[str, Any]:
        """Validate and test a rule against a synthetic sample event without moving any servos."""
        validation = self.config_manager.validate_rule_against_config(rule)
        ev = self.normalizer.normalize_dict(sample_payload, source_mode=SourceMode.SIMULATION)
        if ev is None:
            return {
                "validation": validation.model_dump(mode="json"),
                "matched": False,
                "error": "Sample payload could not be normalized into a valid event.",
            }
        temp_proc = GiftStreakProcessor(self.config_manager.config.streak)
        processed = temp_proc.process(ev)
        temp_engine = RuleEngine([rule], streak_processor=temp_proc)
        eval_res = temp_engine.evaluate(processed, dry_run=True)
        return {
            "validation": validation.model_dump(mode="json"),
            "matched": len(eval_res.matched_rules) > 0,
            "actions": [
                {"rule_id": rid, "rule_name": rname, "action": act.model_dump(mode="json")}
                for rid, rname, act in eval_res.actions_planned
            ],
            "skipped_reasons": eval_res.skipped_reasons,
            "evaluation_latency_ms": eval_res.evaluation_latency_ms,
        }

    def ensure_simulation_allowed(self) -> None:
        if self.supervisor.active_mode == SourceMode.LIVE and self.tiktok_connector.status().state in (
            ConnectionState.CONNECTED,
            ConnectionState.CONNECTING,
            ConnectionState.RECONNECTING,
        ):
            raise RuntimeError(
                "Simulation Lab is blocked while TikTok LIVE mode is active. "
                "Disconnect the live stream first to preserve strict Live/Simulation separation."
            )

    def full_snapshot(self) -> dict[str, Any]:
        total_q = self.servo_manager.total_queue_depth()
        return {
            "timestamp": time.time(),
            "connections": self.supervisor.status_snapshot(),
            "safety": self.safety.status_snapshot(),
            "metrics": self.metrics.snapshot(current_queue_depth=total_q),
            "servos": [s.model_dump(mode="json") for s in self.servo_manager.snapshots()],
            "active_streaks": self.streak_processor.active_streak_count(),
            "recent_events": self.repository.get_recent_events_memory(limit=50),
            "storage": self.repository.stats,
            "dashboard_clients": self.broadcaster.client_count,
            "config_notice": self.config_manager.config.config_notice,
        }
