"""Reproducible load tests with 100, 1,000, and 10,000 simulated events verifying bounded queues and memory."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import psutil
import pytest

from backend.config_manager import ConfigManager
from backend.models.events import SourceMode
from backend.models.servo import CommandAck, ServoCommand
from backend.pipeline.coordinator import PipelineCoordinator
from backend.storage.repository import SQLiteRepository
from backend.transports.base import DeviceCapabilities, DeviceStatus, DeviceTransport


class FastMockTransport(DeviceTransport):
    """In-memory non-blocking transport used to isolate pure software pipeline load limits at 10,000 events."""

    protocol_name = "mock-local"

    def __init__(self, config) -> None:
        super().__init__(config)
        self._capabilities = DeviceCapabilities(
            supports_ack=True,
            supports_heartbeat=True,
            supports_idempotency=True,
            supports_emergency_stop=True,
            supports_physical_feedback=False,
            simulated=True,
        )

    async def connect(self) -> DeviceStatus:
        self._connected = True
        self._last_status = DeviceStatus(
            connected=True,
            simulated=True,
            device_id="load-test-sim",
            protocol=self.protocol_name,
            capabilities=self._capabilities,
        )
        return self._last_status

    async def disconnect(self) -> None:
        self._connected = False

    async def heartbeat(self) -> DeviceStatus:
        return self._last_status

    async def send_command(self, command: ServoCommand) -> CommandAck:
        return CommandAck(
            command_id=command.command_id,
            channel=command.channel,
            status="completed",
            acknowledged_angle=command.target_angle,
            physically_verified=False,
            simulated=True,
            latency_ms=0.1,
        )

    async def send_emergency_stop(self, reason: str = "") -> bool:
        return True


@pytest.mark.parametrize("event_count", [100, 1000, 10000])
async def test_load_bounded_queues_and_memory(event_count: int, tmp_path: Path) -> None:
    base_cfg = json.loads(Path("configs/example_config.json").read_text(encoding="utf-8"))
    base_cfg["safety"]["max_simultaneous_moving_servos"] = 8
    base_cfg["safety"]["power_budget_enabled"] = False
    base_cfg["safety"]["default_cooldown_ms"] = 0
    base_cfg["safety"]["max_commands_per_second_per_servo"] = 50.0
    base_cfg["safety"]["max_commands_per_second_global"] = 200.0
    for s in base_cfg["servos"]:
        s["cooldown_ms"] = 0
        s["max_queue_size"] = 16
    for r in base_cfg["rules"]:
        r["cooldown_ms"] = 0
        r["hold_duration_ms"] = 0
        r["return_angle"] = None

    cfg_path = tmp_path / f"load_cfg_{event_count}.json"
    cfg_path.write_text(json.dumps(base_cfg), encoding="utf-8")

    repo = SQLiteRepository(db_path=tmp_path / f"load_{event_count}.db")
    cm = ConfigManager(config_path=cfg_path, repository=repo)
    await cm.load()
    mock_transport = FastMockTransport(cm.config.transport)
    coord = PipelineCoordinator(config_manager=cm, repository=repo, transport=mock_transport)
    await coord.start()

    proc = psutil.Process(os.getpid())
    rss_before_mb = proc.memory_info().rss / (1024 * 1024)
    max_observed_channel_q = 0

    try:
        t0 = time.perf_counter()
        gifts = [
            ("5655", "Rose", True),
            ("5487", "Finger Heart", True),
            ("5827", "Ice Cream Cone", True),
            ("7032", "Galaxy", False),
        ]
        for idx in range(event_count):
            gid, gname, streakable = gifts[idx % 4]
            ev = coord.normalizer.normalize_dict(
                {
                    "event_type": "gift",
                    "user_id": f"load_u_{idx % 50}",
                    "username": f"load_u_{idx % 50}",
                    "gift_id": gid,
                    "gift_name": gname,
                    "repeat_count": 5 if gid == "5487" else 1,
                    "streakable": streakable,
                    "repeat_end": True,
                    "streak_id": f"load-{idx}",
                },
                source_mode=SourceMode.SIMULATION,
            )
            assert ev is not None
            await coord.ingest_event(ev)
            if idx % 200 == 0:
                await asyncio.sleep(0)  # yield to let channel workers process concurrently
                for ch in range(1, 9):
                    q = coord.servo_manager.get_channel(ch).queue_depth
                    if q > max_observed_channel_q:
                        max_observed_channel_q = q

        elapsed_s = time.perf_counter() - t0
        await coord.servo_manager.wait_idle(timeout_s=5.0)
        rss_after_mb = proc.memory_info().rss / (1024 * 1024)
        rss_growth_mb = rss_after_mb - rss_before_mb

        snap = coord.metrics.snapshot(current_queue_depth=coord.servo_manager.total_queue_depth())
        assert snap["counters"]["events_received"] == event_count
        # Every channel queue MUST remain strictly bounded <= 16
        assert max_observed_channel_q <= 16
        # Memory growth must stay well bounded (no unbounded leak across 10,000 events)
        assert rss_growth_mb < 120.0
        # Responsiveness sanity check
        assert elapsed_s < 15.0
    finally:
        await coord.stop()
