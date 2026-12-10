"""Central pipeline coordinator with reconciled command accounting, diagnostics, and graceful shutdown."""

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
from backend.connectors.tiktok_connector import (
    TikTokLiveConnector,
    check_connector_compatibility,
    validate_tiktok_username,
)
from backend.metrics import MetricsCollector
from backend.models.config import AppConfig
from backend.models.events import EventType, NormalizedEvent, ProcessedEvent, SourceMode
from backend.models.rules import Rule
from backend.models.servo import CommandAck, CommandStatus, ServoCommand, TERMINAL_COMMAND_STATUSES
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
        max_stagger_tasks: int = 256,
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

        self._event_ingest_mono: dict[str, float] = {}
        self._stagger_tasks: dict[asyncio.Task[None], ServoCommand] = {}
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._max_stagger_tasks = max_stagger_tasks
        self._scheduled_delayed_count = 0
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

        await self._cancel_stagger_tasks("Cancelled staggered step during shutdown")

        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            self._background_tasks.clear()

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
            try:
                task = asyncio.create_task(
                    self._process_evaluated_event(proc),
                    name="streak-flush-on-disconnect",
                )
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
            except RuntimeError:
                pass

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

        if len(self._event_ingest_mono) > 5000:
            oldest_key = next(iter(self._event_ingest_mono))
            self._event_ingest_mono.pop(oldest_key, None)
        self._event_ingest_mono[event.event_id] = event.received_at_monotonic

        processed = self.streak_processor.process(event)
        return await self._process_evaluated_event(processed)

    async def _process_evaluated_event(self, processed: ProcessedEvent) -> dict[str, Any]:
        ev = processed.event
        qty = (
            processed.streak_total
            if ev.event_type == EventType.GIFT and processed.streak_completed
            else processed.effective_quantity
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
            if status_label == "unmatched":
                self.metrics.events_unmatched += 1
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
            event_qty = (
                processed.streak_total if ev.event_type == EventType.GIFT else processed.effective_quantity
            )
            if action.delay_ms > 0:
                if len(self._stagger_tasks) >= self._max_stagger_tasks:
                    self.metrics.commands_created += 1
                    self.metrics.commands_dropped_queue += 1
                    reason = f"Dropped: staggered multi-servo task cap ({self._max_stagger_tasks}) reached"
                    self._log_event(
                        ev,
                        quantity=event_qty,
                        matched_rule=rule_name,
                        target_channel=cmd.channel,
                        command_id=cmd.command_id,
                        command_status=CommandStatus.DROPPED.value,
                        latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
                        detail=reason,
                    )
                    dispatched_outcomes.append(
                        {"command_id": cmd.command_id, "channel": cmd.channel, "status": "dropped", "reason": reason}
                    )
                    continue

                self.metrics.commands_created += 1
                self._scheduled_delayed_count += 1
                self._log_event(
                    ev,
                    quantity=event_qty,
                    matched_rule=rule_name,
                    target_channel=cmd.channel,
                    command_id=cmd.command_id,
                    command_status="scheduled",
                    latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
                    detail=f"Scheduled staggered +{action.delay_ms}ms",
                )
                settled_flag = [False]
                task = asyncio.create_task(
                    self._submit_delayed(cmd, action.delay_ms, ev, settled_flag),
                    name=f"stagger-ch-{action.channel}",
                )
                self._stagger_tasks[task] = cmd

                def _on_stagger_done(
                    t: asyncio.Task[None],
                    _cmd: ServoCommand = cmd,
                    _settled: list[bool] = settled_flag,
                ) -> None:
                    self._stagger_tasks.pop(t, None)
                    if not _settled[0]:
                        _settled[0] = True
                        self._scheduled_delayed_count = max(0, self._scheduled_delayed_count - 1)
                        self.metrics.commands_cancelled += 1
                        self._handle_command_update(
                            _cmd,
                            CommandStatus.CANCELLED,
                            None,
                            "Cancelled staggered step before start (E-STOP or shutdown)",
                        )

                task.add_done_callback(_on_stagger_done)
                dispatched_outcomes.append(
                    {"command_id": cmd.command_id, "channel": cmd.channel, "status": "scheduled"}
                )
            else:
                outcome = self.servo_manager.submit(cmd)
                self._log_event(
                    ev,
                    quantity=event_qty,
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

    async def _cancel_stagger_tasks(self, reason: str) -> int:
        pending = list(self._stagger_tasks.keys())
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        return len(pending)

    async def _submit_delayed(
        self,
        cmd: ServoCommand,
        delay_ms: int,
        ev: NormalizedEvent,
        settled_flag: list[bool],
    ) -> None:
        def _mark_settled() -> bool:
            if not settled_flag[0]:
                settled_flag[0] = True
                self._scheduled_delayed_count = max(0, self._scheduled_delayed_count - 1)
                return True
            return False

        try:
            await asyncio.sleep(delay_ms / 1000.0)
            if not _mark_settled():
                return
            if not self._running or self.safety.emergency_stopped:
                self.metrics.commands_cancelled += 1
                reason = "Cancelled before staggered dispatch (E-STOP or shutdown)"
                self._handle_command_update(cmd, CommandStatus.CANCELLED, None, reason)
                return
            cmd.created_monotonic = time.perf_counter()
            outcome = self.servo_manager.submit(cmd, already_counted=True)
            self.repository.update_event_command_outcome(
                cmd.command_id,
                outcome.status.value,
                f"Staggered +{delay_ms}ms: {outcome.reason}",
                latency_ms=(time.perf_counter() - ev.received_at_monotonic) * 1000.0,
            )
            self._notify_dashboard()
        except asyncio.CancelledError:
            if _mark_settled():
                self.metrics.commands_cancelled += 1
                self._handle_command_update(
                    cmd, CommandStatus.CANCELLED, None, "Cancelled staggered step (E-STOP or shutdown)"
                )
            raise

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
        # Propagate final lifecycle status back to the Event Monitor entry so operators see exact outcomes
        if status in TERMINAL_COMMAND_STATUSES and not command.is_return_step:
            self.repository.update_event_command_outcome(
                command.command_id,
                status.value,
                message,
                latency_ms=e2e_ms if e2e_ms > 0 else None,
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
        cancelled_stagger = await self._cancel_stagger_tasks("Cancelled staggered step (E-STOP)")
        device_notified = await self.supervisor.transport.send_emergency_stop(reason)
        self._notify_dashboard()
        return {
            "emergency_stopped": True,
            "reason": reason,
            "pending_commands_cleared": cancelled_queues + cancelled_stagger,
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

    async def run_diagnostics(self) -> dict[str, Any]:
        """Run a concise, operator-friendly connectivity, safety, and readiness check."""
        cfg = self.config_manager.config
        checks: list[dict[str, Any]] = []

        # 1. Microcontroller connectivity & capability discovery
        dev_status = await self.supervisor.force_heartbeat()
        caps = dev_status.capabilities
        if dev_status.connected:
            if dev_status.simulated:
                checks.append(
                    {
                        "id": "microcontroller",
                        "status": "warn",
                        "title": f"Virtual Microcontroller Connected ({dev_status.protocol.upper()})",
                        "detail": (
                            f"Device '{dev_status.device_id}' responded in {dev_status.heartbeat_latency_ms} ms. "
                            "Simulated responses are active — switch Settings to your LAN microcontroller IP for physical hardware."
                        ),
                    }
                )
            else:
                checks.append(
                    {
                        "id": "microcontroller",
                        "status": "ok",
                        "title": f"Hardware Microcontroller Connected ({dev_status.protocol.upper()})",
                        "detail": (
                            f"Device '{dev_status.device_id}' (firmware {dev_status.firmware_version}) "
                            f"responded in {dev_status.heartbeat_latency_ms} ms."
                        ),
                    }
                )
        else:
            checks.append(
                {
                    "id": "microcontroller",
                    "status": "error",
                    "title": f"Microcontroller Unreachable ({cfg.transport.protocol.upper()})",
                    "detail": dev_status.error
                    or f"Could not reach {cfg.transport.host}:{cfg.transport.port}. Start the Virtual MCU or verify LAN IP/port/token.",
                }
            )

        # 2. Safe retry / idempotency alignment
        if cfg.transport.device_supports_idempotency and not caps.supports_idempotency:
            checks.append(
                {
                    "id": "idempotency",
                    "status": "warn",
                    "title": "Retry Guard Disabled (Device Lacks Idempotency)",
                    "detail": (
                        "Settings enabled retries, but the connected device does not declare command_id deduplication. "
                        "LivePulse will NOT blindly retry movement commands."
                    ),
                }
            )
        else:
            checks.append(
                {
                    "id": "idempotency",
                    "status": "ok",
                    "title": "Command Retry Policy Aligned",
                    "detail": (
                        "Idempotent bounded retries active (device confirms command_id deduplication)."
                        if (cfg.transport.device_supports_idempotency and caps.supports_idempotency)
                        else "Automatic retries disabled (safe default for non-idempotent devices)."
                    ),
                }
            )

        # 3. Physical feedback transparency
        checks.append(
            {
                "id": "physical_feedback",
                "status": "ok" if caps.supports_physical_feedback else "warn",
                "title": "Position Verification Mode",
                "detail": (
                    "Hardware reports physical sensor verification."
                    if caps.supports_physical_feedback
                    else "Open-loop / simulated mode: acknowledgements confirm command receipt, NOT verified physical servo travel."
                ),
            }
        )

        # 4. TikTokLive connector & username readiness
        compat_ok, version, compat_msg = check_connector_compatibility()
        tt_status = self.tiktok_connector.status()
        if not compat_ok:
            checks.append(
                {
                    "id": "tiktok_connector",
                    "status": "error",
                    "title": "TikTokLive Connector Incompatible",
                    "detail": compat_msg,
                }
            )
        elif not cfg.tiktok.username:
            checks.append(
                {
                    "id": "tiktok_connector",
                    "status": "warn",
                    "title": f"TikTokLive v{version} Ready (No Username Set)",
                    "detail": "Enter a creator handle in Overview or Settings when ready to connect to a live public stream.",
                }
            )
        else:
            valid_u, msg_u = validate_tiktok_username(cfg.tiktok.username)
            checks.append(
                {
                    "id": "tiktok_connector",
                    "status": "ok" if valid_u else "error",
                    "title": f"TikTokLive v{version} ({tt_status.state.value.upper()})",
                    "detail": (
                        f"Target handle '@{msg_u}'. Unofficial community API (Modified AGPL-3.0) with EulerStream signing."
                        if valid_u
                        else msg_u
                    ),
                }
            )

        # 5. Configuration rules & default credentials check
        example_count = sum(1 for r in cfg.rules if r.is_example and r.enabled)
        default_tok = cfg.transport.auth_token == "livepulse-local-dev-token"
        if example_count > 0 or default_tok:
            notes = []
            if example_count > 0:
                notes.append(f"{example_count} enabled rule(s) are still [EXAMPLE] templates")
            if default_tok:
                notes.append("default dev auth_token is active (change before physical LAN deployment)")
            checks.append(
                {
                    "id": "config_hygiene",
                    "status": "warn",
                    "title": "Pre-Production Configuration Notice",
                    "detail": "; ".join(notes) + ".",
                }
            )
        else:
            checks.append(
                {
                    "id": "config_hygiene",
                    "status": "ok",
                    "title": "Configuration Hygiene",
                    "detail": f"{len(cfg.rules)} custom rule(s) validated; non-default device token set.",
                }
            )

        # 6. Storage & Command Accounting Reconciliation
        recon = self.metrics.reconciliation(
            current_queue_depth=self.servo_manager.total_queue_depth(),
            scheduled_delayed=self._scheduled_delayed_count,
        )
        db_stats = self.repository.stats
        checks.append(
            {
                "id": "storage_and_accounting",
                "status": "ok" if (db_stats["db_errors"] == 0 and recon["reconciled"]) else "error",
                "title": "Storage & Command Accounting",
                "detail": (
                    f"SQLite size {round(db_stats['db_size_bytes'] / 1024.0, 1)} KB, "
                    f"DB errors={db_stats['db_errors']}, "
                    f"command reconciliation={'OK' if recon['reconciled'] else 'MISMATCH'} "
                    f"(created={recon['created']}, unaccounted={recon['unaccounted']})."
                ),
            }
        )

        overall = "ok"
        if any(c["status"] == "error" for c in checks):
            overall = "error"
        elif any(c["status"] == "warn" for c in checks):
            overall = "warn"

        return {
            "overall": overall,
            "timestamp": time.time(),
            "checks": checks,
            "device": dev_status.model_dump(mode="json"),
            "command_reconciliation": recon,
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
        self.metrics.duplicate_acks_ignored = self.supervisor.transport.duplicate_acks_ignored
        return {
            "timestamp": time.time(),
            "connections": self.supervisor.status_snapshot(),
            "safety": self.safety.status_snapshot(),
            "metrics": self.metrics.snapshot(
                current_queue_depth=total_q,
                scheduled_delayed=self._scheduled_delayed_count,
            ),
            "servos": [s.model_dump(mode="json") for s in self.servo_manager.snapshots()],
            "active_streaks": self.streak_processor.active_streak_count(),
            "recent_events": self.repository.get_recent_events_memory(limit=50),
            "storage": self.repository.stats,
            "dashboard_clients": self.broadcaster.client_count,
            "config_notice": self.config_manager.config.config_notice,
        }
