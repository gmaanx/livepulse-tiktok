"""Phase 9 regression tests: command reconciliation, fairness, concurrency, security, backup/restore, diagnostics, and retention."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from backend.config_manager import ConfigManager
from backend.errors import SECRET_SENTINEL
from backend.main import create_app
from backend.metrics import MetricsCollector
from backend.models.config import AppConfig, SafetyConfig, ServoChannelConfig, StreakConfig, TransportConfig
from backend.models.events import EventType, GiftMetadata, NormalizedEvent, SourceMode
from backend.models.rules import Rule, ServoActionSpec
from backend.models.servo import CommandAck, CommandStatus, QueuePolicy, ServoCommand
from backend.pipeline.coordinator import PipelineCoordinator
from backend.pipeline.rule_engine import RuleEngine
from backend.pipeline.streak_processor import GiftStreakProcessor
from backend.safety.controller import SafetyController
from backend.servo.manager import EightServoManager
from backend.storage.repository import SQLiteRepository
from backend.transports.base import DeviceCapabilities, DeviceStatus, DeviceTransport, TransportError
from simulator.virtual_mcu import VirtualMicrocontrollerCore, create_virtual_mcu_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _LocalMcuServer:
    def __init__(self, latency_ms: int = 5) -> None:
        self.core = VirtualMicrocontrollerCore(
            device_id="hardening-mcu",
            auth_token="hardening-secret-token",
            movement_latency_ms=latency_ms,
            supports_idempotency=True,
        )
        self.port = _free_port()
        self.server = uvicorn.Server(
            uvicorn.Config(create_virtual_mcu_app(self.core), host="127.0.0.1", port=self.port, log_level="error")
        )
        self._thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 8.0
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)

    def stop(self) -> None:
        self.server.should_exit = True
        self._thread.join(timeout=5.0)


@pytest.mark.asyncio
async def test_command_reconciliation_all_lifecycle_outcomes(tmp_path: Path) -> None:
    """Every single command outcome (ack, safety rejected, dropped, replaced, coalesced, expired, failed, cancelled, unknown, return step) must reconcile to unaccounted == 0."""
    servos = [
        ServoChannelConfig(channel=1, max_queue_size=1, queue_policy=QueuePolicy.DROP_NEWEST, cooldown_ms=0),
        ServoChannelConfig(channel=2, max_queue_size=4, queue_policy=QueuePolicy.REPLACE_PENDING, cooldown_ms=0),
        ServoChannelConfig(channel=3, max_queue_size=4, queue_policy=QueuePolicy.COALESCE, cooldown_ms=0),
        ServoChannelConfig(channel=4, max_queue_size=4, queue_policy=QueuePolicy.FIFO, cooldown_ms=0),
        ServoChannelConfig(channel=5, max_queue_size=4, queue_policy=QueuePolicy.FIFO, cooldown_ms=0),
        ServoChannelConfig(channel=6, max_queue_size=4, queue_policy=QueuePolicy.FIFO, cooldown_ms=0),
        ServoChannelConfig(channel=7, max_queue_size=4, queue_policy=QueuePolicy.FIFO, cooldown_ms=0),
        ServoChannelConfig(channel=8, max_queue_size=4, queue_policy=QueuePolicy.FIFO, cooldown_ms=0),
    ]
    cfg = AppConfig(
        servos=servos,
        safety=SafetyConfig(
            max_simultaneous_moving_servos=8,
            power_budget_enabled=False,
            default_cooldown_ms=0,
            max_commands_per_second_per_servo=50.0,
            max_commands_per_second_global=200.0,
        ),
        rules=[
            Rule(
                id="stagger-rule",
                name="Staggered Multi",
                event_type=EventType.SHARE,
                actions=[
                    ServoActionSpec(channel=7, target_angle=120.0, movement_duration_ms=100, delay_ms=0),
                    ServoActionSpec(channel=8, target_angle=130.0, movement_duration_ms=100, delay_ms=1500),
                ],
            )
        ],
    )
    cfg_path = tmp_path / "recon_cfg.json"
    cfg_path.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")

    gate_ch1_2_3 = asyncio.Event()

    class _ScriptedTransport(DeviceTransport):
        protocol_name = "scripted"

        async def connect(self) -> DeviceStatus:
            self._connected = True
            self._capabilities = DeviceCapabilities(supports_idempotency=False, simulated=True)
            self._last_status = DeviceStatus(connected=True, simulated=True, capabilities=self._capabilities)
            return self._last_status

        async def disconnect(self) -> None:
            self._connected = False

        async def heartbeat(self) -> DeviceStatus:
            return self._last_status

        async def send_emergency_stop(self, reason: str = "") -> bool:
            return True

        async def send_command(self, command: ServoCommand) -> CommandAck:
            if command.channel in (1, 2, 3):
                await gate_ch1_2_3.wait()
            if command.channel == 5:
                return CommandAck(
                    command_id=command.command_id,
                    channel=5,
                    status="rejected",
                    simulated=True,
                    message="Simulated device rejection",
                )
            if command.channel == 6:
                raise TransportError(
                    "Simulated timeout with unknown execution",
                    code="timeout",
                    outcome_unknown=True,
                )
            return CommandAck(
                command_id=command.command_id,
                channel=command.channel,
                status="completed",
                acknowledged_angle=command.target_angle,
                simulated=True,
                latency_ms=1.0,
            )

    repo = SQLiteRepository(db_path=tmp_path / "recon.db")
    cm = ConfigManager(config_path=cfg_path, repository=repo)
    await cm.load()
    transport = _ScriptedTransport(cm.config.transport)
    coord = PipelineCoordinator(config_manager=cm, repository=repo, transport=transport)
    await coord.start()

    try:
        # 1. Safety rejected (angle > max_angle=165)
        out_rej = coord.servo_manager.submit(ServoCommand(channel=4, target_angle=179.0))
        assert out_rej.status == CommandStatus.REJECTED

        # 2. Expired command
        out_exp = coord.servo_manager.submit(
            ServoCommand(channel=4, target_angle=100.0, expires_at=time.time() - 1.0)
        )
        assert out_exp.status == CommandStatus.EXPIRED

        # 3. Ack + automatic return_angle step (creates 2 commands total, both acknowledged)
        coord.servo_manager.submit(
            ServoCommand(channel=4, target_angle=120.0, hold_duration_ms=20, return_angle=90.0)
        )

        # 4. Failed (device rejection) on ch 5
        coord.servo_manager.submit(ServoCommand(channel=5, target_angle=110.0))

        # 5. Execution unknown (timeout) on ch 6
        coord.servo_manager.submit(ServoCommand(channel=6, target_angle=110.0))

        # 6. Drop newest (ch 1), Replace pending (ch 2), Coalesce (ch 3) while workers block on gate
        coord.servo_manager.submit(ServoCommand(channel=1, target_angle=100.0))
        await asyncio.sleep(0.03)  # Let worker pop #1
        coord.servo_manager.submit(ServoCommand(channel=1, target_angle=110.0))  # fills max_queue_size=1
        out_drop = coord.servo_manager.submit(ServoCommand(channel=1, target_angle=120.0))  # DROPPED
        assert out_drop.status == CommandStatus.DROPPED

        coord.servo_manager.submit(ServoCommand(channel=2, target_angle=100.0))
        await asyncio.sleep(0.03)
        coord.servo_manager.submit(ServoCommand(channel=2, target_angle=110.0))
        out_repl = coord.servo_manager.submit(ServoCommand(channel=2, target_angle=125.0))  # REPLACED previous
        assert out_repl.replaced_command_id is not None

        coord.servo_manager.submit(ServoCommand(channel=3, target_angle=100.0))
        await asyncio.sleep(0.03)
        coord.servo_manager.submit(ServoCommand(channel=3, target_angle=110.0))
        out_coal = coord.servo_manager.submit(ServoCommand(channel=3, target_angle=130.0))  # COALESCED
        assert out_coal.status == CommandStatus.COALESCED

        gate_ch1_2_3.set()
        await coord.servo_manager.wait_idle(timeout_s=5.0)
        await asyncio.sleep(0.1)  # Allow return step on ch 4 to complete

        # 7. Staggered delayed command cancelled by E-STOP
        share_ev = coord.normalizer.normalize_dict(
            {"event_type": "share", "user_id": "u1", "username": "u1"},
            source_mode=SourceMode.SIMULATION,
        )
        assert share_ev is not None
        await coord.ingest_event(share_ev)
        await asyncio.sleep(0.05)
        await coord.emergency_stop("Testing staggered cancellation")
        await coord.servo_manager.wait_idle(timeout_s=3.0)

        recon = coord.metrics.reconciliation(
            current_queue_depth=coord.servo_manager.total_queue_depth(),
            scheduled_delayed=coord._scheduled_delayed_count,
        )
        outcomes = recon["breakdown"]
        assert outcomes["acknowledged"] >= 6
        assert outcomes["rejected_safety"] >= 1
        assert outcomes["dropped_queue"] >= 1
        assert outcomes["replaced"] >= 1
        assert outcomes["coalesced"] >= 1
        assert outcomes["expired"] >= 1
        assert outcomes["failed"] >= 1
        assert outcomes["cancelled"] >= 1
        assert outcomes["execution_unknown"] >= 1
        assert recon["unaccounted"] == 0
        assert recon["reconciled"] is True
    finally:
        await coord.stop()


@pytest.mark.asyncio
async def test_safety_motion_slot_fifo_fairness_no_starvation() -> None:
    """All 8 channels competing for 2 simultaneous motion slots must make fair FIFO progress without starving high channels."""
    cfg = AppConfig(
        safety=SafetyConfig(
            max_simultaneous_moving_servos=2,
            power_budget_enabled=False,
            default_cooldown_ms=0,
            max_commands_per_second_per_servo=50.0,
            max_commands_per_second_global=200.0,
        ),
        servos=[ServoChannelConfig(channel=i, cooldown_ms=0, max_queue_size=8) for i in range(1, 9)],
    )
    safety = SafetyController(cfg)
    metrics = MetricsCollector()

    active_now = 0
    max_observed_active = 0
    completed_per_channel: dict[int, int] = {i: 0 for i in range(1, 9)}

    async def dispatch(cmd: ServoCommand) -> CommandAck:
        nonlocal active_now, max_observed_active
        active_now += 1
        max_observed_active = max(max_observed_active, active_now)
        await asyncio.sleep(0.015)
        active_now -= 1
        completed_per_channel[cmd.channel] += 1
        return CommandAck(
            command_id=cmd.command_id,
            channel=cmd.channel,
            status="completed",
            acknowledged_angle=cmd.target_angle,
            simulated=True,
        )

    mgr = EightServoManager(config=cfg, safety=safety, dispatch_fn=dispatch, metrics=metrics)
    await mgr.start()
    try:
        # Submit 2 commands to every channel simultaneously
        for _ in range(2):
            for ch in range(1, 9):
                mgr.submit(ServoCommand(channel=ch, target_angle=110.0, expires_at=time.time() + 5.0))
        await mgr.wait_idle(timeout_s=8.0)

        assert max_observed_active <= 2
        for ch in range(1, 9):
            assert completed_per_channel[ch] == 2, f"Channel {ch} starved: {completed_per_channel}"
        recon = metrics.reconciliation(current_queue_depth=mgr.total_queue_depth())
        assert recon["reconciled"] is True
        assert recon["unaccounted"] == 0
    finally:
        await mgr.stop()


@pytest.mark.asyncio
async def test_config_concurrency_rollback_secret_masking_backup_restore_and_ssrf(tmp_path: Path) -> None:
    """Verify hot-reload locking, atomic rollback, secret masking, backup/restore, host validation, and SSRF guard."""
    mcu = _LocalMcuServer(latency_ms=5)
    mcu.start()
    cfg_path = tmp_path / "cfg.json"
    db_path = tmp_path / "livepulse.db"

    base_cfg = AppConfig(
        transport=TransportConfig(
            protocol="http",
            host="127.0.0.1",
            port=mcu.port,
            auth_token="hardening-secret-token",
        )
    )
    cfg_path.write_text(base_cfg.model_dump_json(indent=2), encoding="utf-8")

    # 1. Host injection validation rejected by Pydantic
    with pytest.raises(ValueError):
        TransportConfig(host="192.168.1.50/evil?x=1")
    with pytest.raises(ValueError):
        TransportConfig(mqtt_topic_prefix="livepulse/+/bad")

    # 2. Atomic rollback on failing hot-reload listener
    repo = SQLiteRepository(db_path=db_path)
    await repo.initialize()
    cm = ConfigManager(config_path=cfg_path, repository=repo)
    await cm.load()

    should_fail = True

    async def flaky_listener(new_cfg: AppConfig) -> None:
        if should_fail:
            raise RuntimeError("Simulated transport rebind failure")

    cm.on_change(flaky_listener)
    orig_notice = cm.config.config_notice
    with pytest.raises(RuntimeError, match="Simulated transport rebind failure"):
        await cm.update_config(cm.config.model_copy(update={"config_notice": "ShouldRollback"}))
    assert cm.config.config_notice == orig_notice

    # 3. Concurrent hot-reload rule upserts do not drop updates
    should_fail = False
    rules_to_add = [
        Rule(
            id=f"conc-rule-{i}",
            name=f"Concurrent {i}",
            event_type=EventType.COMMENT,
            comment_contains=f"kw{i}",
            actions=[ServoActionSpec(channel=(i % 8) + 1, target_angle=100.0)],
        )
        for i in range(6)
    ]
    await asyncio.gather(*(cm.upsert_rule(r) for r in rules_to_add))
    saved_ids = {r.id for r in cm.config.rules}
    for r in rules_to_add:
        assert r.id in saved_ids
    await repo.close()

    # 4. Full FastAPI app check: secret masking, backup/restore, diagnostics, Event Monitor live status, SSRF block
    app = create_app(config_path=cfg_path, db_path=db_path)
    try:
        async with app.router.lifespan_context(app):
            transport_asgi = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport_asgi, base_url="http://test") as client:
                # Secret is masked by default
                r_cfg = await client.get("/api/config")
                assert r_cfg.status_code == 200
                masked_cfg = r_cfg.json()
                assert masked_cfg["transport"]["auth_token"] == SECRET_SENTINEL

                # Saving config with SECRET_SENTINEL preserves the real secret in backend
                masked_cfg["config_notice"] = "LivePulse Updated"
                r_put = await client.put("/api/config", json=masked_cfg)
                assert r_put.status_code == 200
                assert app.state.coordinator.config_manager.config.transport.auth_token == "hardening-secret-token"

                # Create explicit backup, modify config, then restore backup
                r_bk = await client.post("/api/config/backups", json={"label": "Before test change"})
                assert r_bk.status_code == 200
                backup_id = r_bk.json()["id"]

                r_list = await client.get("/api/config/backups")
                assert r_list.status_code == 200
                assert any(b["id"] == backup_id for b in r_list.json())

                modified = r_put.json()
                modified["config_notice"] = "Temporary Broken Notice"
                await client.put("/api/config", json=modified)
                assert app.state.coordinator.config_manager.config.config_notice == "Temporary Broken Notice"

                r_restore = await client.post(f"/api/config/restore/{backup_id}")
                assert r_restore.status_code == 200
                assert app.state.coordinator.config_manager.config.config_notice == "LivePulse Updated"

                # Diagnostics endpoint
                r_diag = await client.get("/api/diagnostics")
                assert r_diag.status_code == 200
                diag = r_diag.json()
                check_ids = {c["id"] for c in diag["checks"]}
                assert {"microcontroller", "idempotency", "physical_feedback", "tiktok_connector", "storage_and_accounting"}.issubset(check_ids)
                assert diag["command_reconciliation"]["reconciled"] is True

                # Event Monitor transitions from 'queued' -> 'completed' once device acks
                r_rule = await client.post(
                    "/api/rules",
                    json={
                        "id": "rose-check",
                        "name": "Rose Check",
                        "event_type": "gift",
                        "gift_name": "Rose",
                        "actions": [{"channel": 1, "target_angle": 125, "movement_duration_ms": 200}],
                    },
                )
                assert r_rule.status_code == 200

                r_sim = await client.post(
                    "/api/sim/event",
                    json={
                        "event_type": "gift",
                        "user_id": "u_diag",
                        "username": "u_diag",
                        "gift_id": "5655",
                        "gift_name": "Rose",
                        "repeat_count": 1,
                        "streakable": False,
                        "repeat_end": True,
                    },
                )
                assert r_sim.status_code == 200
                await app.state.coordinator.servo_manager.wait_idle(timeout_s=4.0)
                await app.state.coordinator.repository.flush()

                r_events = await client.get("/api/events?limit=10")
                assert r_events.status_code == 200
                rose_rows = [e for e in r_events.json() if e.get("gift_name") == "Rose"]
                assert len(rose_rows) >= 1
                assert rose_rows[0]["command_status"] == "completed"

                # SSRF guard: non-LAN host blocked on /api/sim/mcu-faults
                non_lan_cfg = app.state.coordinator.config_manager.config.model_copy(
                    update={
                        "transport": app.state.coordinator.config_manager.config.transport.model_copy(
                            update={"host": "example.com"}
                        )
                    }
                )
                await app.state.coordinator.config_manager.update_config(non_lan_cfg)
                r_ssrf = await client.post("/api/sim/mcu-faults", json={"reset_all": True})
                assert r_ssrf.status_code == 403
    finally:
        mcu.stop()


@pytest.mark.asyncio
async def test_sqlite_retention_prunes_both_tables_under_concurrency(tmp_path: Path) -> None:
    """SQLite retention must prune BOTH event_logs and command_logs and stay lock-safe under concurrent reads/writes."""
    repo = SQLiteRepository(db_path=tmp_path / "retention.db", db_retention_rows=20)
    await repo.initialize()
    try:
        for i in range(60):
            repo.record_event_log(
                {
                    "event_id": f"ev-{i}",
                    "timestamp": time.time(),
                    "source_mode": "simulation",
                    "event_type": "like",
                    "username": f"u{i}",
                    "quantity": 1,
                    "command_id": f"cmd-{i}",
                    "command_status": "queued",
                    "latency_ms": 0.5,
                    "detail": "ok",
                }
            )
            repo.record_command_log(
                {
                    "command_id": f"cmd-{i}",
                    "event_id": f"ev-{i}",
                    "created_at": time.time(),
                    "expires_at": time.time() + 10.0,
                    "source_mode": "simulation",
                    "channel": (i % 8) + 1,
                    "target_angle": 110.0,
                    "movement_duration_ms": 200,
                    "status": "completed",
                    "acknowledged_angle": 110.0,
                    "physically_verified": False,
                    "simulated": True,
                    "latency_ms": 2.0,
                    "message": "done",
                }
            )
            repo.update_event_command_outcome(f"cmd-{i}", "completed", "Done")

        # Concurrent flushes & queries
        results = await asyncio.gather(
            repo.flush(force_prune=True),
            repo.query_event_logs(limit=100),
            repo.query_command_logs(limit=100),
            repo.flush(force_prune=True),
        )
        ev_rows = await repo.query_event_logs(limit=100)
        cmd_rows = await repo.query_command_logs(limit=100)
        assert len(ev_rows) <= 20
        assert len(cmd_rows) <= 20
        assert all(r["command_status"] == "completed" for r in ev_rows)
        assert repo.stats["db_errors"] == 0
        assert repo.stats["db_size_bytes"] > 0
        assert isinstance(results[1], list)
    finally:
        await repo.close()


def test_bounded_memory_streak_processor_and_rule_engine_cleanup() -> None:
    """Active streaks must stay bounded under spam and deleted rules must clean up cooldown memory."""
    proc = GiftStreakProcessor(StreakConfig(streak_timeout_ms=60000), max_active_streaks=100)
    for i in range(500):
        ev = NormalizedEvent(
            dedup_key=f"spam-{i}",
            event_type=EventType.GIFT,
            source_mode=SourceMode.SIMULATION,
            user_id=f"spammer-{i}",
            username=f"spammer-{i}",
            gift=GiftMetadata(
                gift_id="5655",
                gift_name="Rose",
                repeat_count=1,
                streakable=True,
                repeat_end=False,
                streak_id=f"s-{i}",
            ),
        )
        proc.process(ev)
    assert proc.active_streak_count() <= 100

    r1 = Rule(
        id="temp-rule",
        name="Temp",
        event_type=EventType.FOLLOW,
        cooldown_ms=5000,
        actions=[ServoActionSpec(channel=1, target_angle=120.0)],
    )
    engine = RuleEngine([r1])
    follow_ev = NormalizedEvent(
        dedup_key="follow-u1",
        event_type=EventType.FOLLOW,
        source_mode=SourceMode.SIMULATION,
        user_id="u1",
        username="u1",
    )
    processed = proc.process(follow_ev)
    res = engine.evaluate(processed)
    assert len(res.matched_rules) == 1
    assert "temp-rule" in engine._rule_last_fired

    engine.reload([])
    assert "temp-rule" not in engine._rule_last_fired
