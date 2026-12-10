"""Direct tests for VirtualMicrocontrollerCore and its HTTP API."""

from __future__ import annotations

import time

import httpx

from simulator.virtual_mcu import FaultUpdateRequest


async def test_virtual_mcu_auth_history_faults_and_simulated_labels(virtual_mcu_server) -> None:
    core, host, port = virtual_mcu_server
    base = f"http://{host}:{port}"

    async with httpx.AsyncClient(base_url=base, timeout=2.0) as client:
        # Unauthenticated request rejected with 401
        r_unauth = await client.get("/api/v1/heartbeat")
        assert r_unauth.status_code == 401

        headers = {"X-LivePulse-Token": "test-token"}
        r_hb = await client.get("/api/v1/heartbeat", headers=headers)
        assert r_hb.status_code == 200
        hb = r_hb.json()
        assert hb["simulated"] is True
        assert hb["physically_verified"] is False
        assert hb["capabilities"]["channels"] == 8

        # Send valid command
        r_cmd = await client.post(
            "/api/v1/command",
            headers=headers,
            json={
                "command_id": "vmcu-cmd-1",
                "channel": 3,
                "target_angle": 125.0,
                "movement_duration_ms": 300,
                "timestamp": time.time(),
                "expires_at": time.time() + 5.0,
            },
        )
        assert r_cmd.status_code == 200
        ack = r_cmd.json()
        assert ack["status"] == "completed"
        assert ack["simulated"] is True
        assert ack["physically_verified"] is False
        assert ack["acknowledged_angle"] == 125.0

        # Expired command rejected by MCU
        r_exp = await client.post(
            "/api/v1/command",
            headers=headers,
            json={
                "command_id": "vmcu-cmd-expired",
                "channel": 3,
                "target_angle": 80.0,
                "movement_duration_ms": 300,
                "timestamp": time.time() - 10.0,
                "expires_at": time.time() - 1.0,
            },
        )
        assert r_exp.status_code == 200
        assert r_exp.json()["status"] == "rejected"
        assert r_exp.json()["error_code"] == "command_expired"

        # Inject 100% error rate
        core.update_faults(FaultUpdateRequest(error_rate=1.0))
        r_err = await client.post(
            "/api/v1/command",
            headers=headers,
            json={
                "command_id": "vmcu-cmd-err",
                "channel": 4,
                "target_angle": 100.0,
                "movement_duration_ms": 300,
            },
        )
        assert r_err.status_code == 200
        assert r_err.json()["status"] == "error"
        assert r_err.json()["simulated"] is True

        # Recover & inspect history and status
        core.update_faults(FaultUpdateRequest(reset_all=True))
        r_hist = await client.get("/api/v1/history", headers=headers)
        assert r_hist.status_code == 200
        assert len(r_hist.json()) >= 3

        r_status = await client.get("/api/v1/status", headers=headers)
        assert r_status.status_code == 200
        assert len(r_status.json()["channels"]) == 8
