"""End-to-end integration tests: FastAPI + Pipeline + SQLite + real localhost Virtual MCU."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx

from backend.main import create_app
from backend.storage.repository import SQLiteRepository


async def test_full_e2e_pipeline_over_local_network(virtual_mcu_server, tmp_path: Path) -> None:
    core, mcu_host, mcu_port = virtual_mcu_server

    # Seed config pointing at real local TCP virtual MCU
    base_cfg = json.loads(Path("configs/example_config.json").read_text(encoding="utf-8"))
    base_cfg["transport"]["protocol"] = "http"
    base_cfg["transport"]["host"] = mcu_host
    base_cfg["transport"]["port"] = mcu_port
    base_cfg["transport"]["auth_token"] = "test-token"
    base_cfg["safety"]["max_simultaneous_moving_servos"] = 4
    base_cfg["safety"]["max_power_budget_ma"] = 2000
    base_cfg["safety"]["default_cooldown_ms"] = 0
    for s in base_cfg["servos"]:
        s["cooldown_ms"] = 0
    for r in base_cfg["rules"]:
        r["cooldown_ms"] = 0
        r["hold_duration_ms"] = 0
        r["return_angle"] = None

    cfg_path = tmp_path / "test_config.json"
    cfg_path.write_text(json.dumps(base_cfg), encoding="utf-8")
    db_path = tmp_path / "test_livepulse.db"

    app = create_app(
        config_path=cfg_path,
        db_path=db_path,
        log_dir=tmp_path / "logs",
        serve_frontend=False,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Health & device connected
            r_health = await client.get("/api/health")
            assert r_health.status_code == 200
            assert r_health.json()["device_connected"] is True

            # 2. Trigger simultaneous events across all channels (Gift, Streak, Like, Comment, Follow, Share)
            r_sim = await client.post("/api/sim/simultaneous")
            assert r_sim.status_code == 200
            assert r_sim.json()["events_emitted"] == 8

            # Wait for async channel workers to drain over localhost HTTP to Virtual MCU
            coord = app.state.coordinator
            assert await coord.servo_manager.wait_idle(timeout_s=5.0)

            # Verify all 8 servos received and executed commands on the Virtual MCU!
            r_servos = await client.get("/api/servos")
            servos = r_servos.json()
            assert len(servos) == 8
            for ch in range(1, 9):
                assert core.channels[ch].commands_executed >= 1
                assert servos[ch - 1]["feedback_level"] == "simulated_acknowledged"
                assert servos[ch - 1]["physically_verified_angle"] is None

            # 3. Gift streak with duplicates & out-of-order packets triggers on_threshold ONCE
            before_ch2 = core.channels[2].commands_executed
            r_streak = await client.post(
                "/api/sim/streak",
                json={
                    "username": "streaker1",
                    "gift_id": "5487",
                    "gift_name": "Finger Heart",
                    "total_repeats": 6,
                    "interval_ms": 10,
                    "include_duplicate": True,
                    "include_out_of_order": True,
                },
            )
            assert r_streak.status_code == 200
            assert await coord.servo_manager.wait_idle(timeout_s=3.0)
            assert core.channels[2].commands_executed == before_ch2 + 1

            # 4. Unsafe manual angle is rejected with 422
            r_bad = await client.post(
                "/api/servos/1/manual",
                json={"target_angle": 179.0, "movement_duration_ms": 400},
            )
            assert r_bad.status_code == 422

            # 5. Hot-reload rule creation + dry-run test without restart
            new_rule = {
                "id": "hot-rule-follow",
                "name": "Hot Follow Rule Ch 8",
                "event_type": "follow",
                "target_channel": 8,
                "target_angle": 155.0,
                "movement_duration_ms": 250,
                "hold_duration_ms": 0,
                "return_angle": None,
                "cooldown_ms": 0,
                "priority": 300,
                "enabled": True,
            }
            r_test = await client.post(
                "/api/rules/test",
                json={"rule": new_rule, "sample_event": {"event_type": "follow", "username": "tester"}},
            )
            assert r_test.status_code == 200
            assert r_test.json()["matched"] is True

            r_save = await client.post("/api/rules", json=new_rule)
            assert r_save.status_code == 200

            # 6. Emergency stop blocks new moves; manual reset restores control
            r_estop = await client.post("/api/safety/estop", json={"reason": "E2E E-STOP"})
            assert r_estop.status_code == 200
            assert r_estop.json()["emergency_stopped"] is True
            assert core.emergency_stopped is True

            r_blocked = await client.post(
                "/api/servos/1/manual",
                json={"target_angle": 90.0, "movement_duration_ms": 300},
            )
            assert r_blocked.status_code == 422

            r_reset = await client.post("/api/safety/reset", json={"move_to_safe": True})
            assert r_reset.status_code == 200
            assert await coord.servo_manager.wait_idle(timeout_s=3.0)

            # 7. Event monitor search returns persisted events
            r_events = await client.get("/api/events?limit=50")
            assert r_events.status_code == 200
            assert len(r_events.json()) >= 8

    # 8. Verify restart safety: any leftover 'queued' row in SQLite is marked 'expired' on next startup
    repo = SQLiteRepository(db_path=db_path)
    await repo.initialize()
    assert repo._conn is not None
    await repo._conn.execute(
        """
        INSERT INTO command_logs (
            command_id, event_id, created_at, expires_at, source_mode,
            channel, target_angle, movement_duration_ms, status, message
        ) VALUES ('leftover-cmd-1', 'ev-old', ?, ?, 'simulation', 1, 90.0, 300, 'queued', 'pending')
        """,
        (time.time() - 10, time.time() + 100),
    )
    await repo._conn.commit()
    await repo.close()

    # Re-initialize simulates application restart
    repo2 = SQLiteRepository(db_path=db_path)
    await repo2.initialize()
    cmds = await repo2.query_command_logs(limit=200)
    leftover = next(c for c in cmds if c["command_id"] == "leftover-cmd-1")
    assert leftover["status"] == "expired"
    await repo2.close()
