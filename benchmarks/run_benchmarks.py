"""
Reproducible local benchmark suite for LivePulse.

Runs 100, 1,000, and 10,000 simulated events against:
1. Full end-to-end local TCP HTTP pipeline with the standalone Virtual Microcontroller (100 & 1,000 events).
2. High-throughput software pipeline benchmark (100, 1,000, and 10,000 events) measuring exact
   normalization, rule evaluation, queue wait, dispatch, ack, E2E latencies (p50/p95/p99),
   CPU %, memory RSS MB, and peak queue depths.

NOTE: All measurements reflect LOCAL simulated workloads, NEVER live TikTok CDN or physical servo travel latency.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil
import uvicorn

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config_manager import ConfigManager
from backend.models.events import SourceMode
from backend.models.servo import CommandAck, ServoCommand
from backend.pipeline.coordinator import PipelineCoordinator
from backend.storage.repository import SQLiteRepository
from backend.transports.base import DeviceCapabilities, DeviceStatus, DeviceTransport
from simulator.virtual_mcu import VirtualMicrocontrollerCore, create_virtual_mcu_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _LocalMcuThread:
    def __init__(self, latency_ms: int = 0) -> None:
        self.core = VirtualMicrocontrollerCore(
            device_id="bench-virtual-mcu",
            auth_token="bench-token",
            movement_latency_ms=latency_ms,
            supports_idempotency=True,
        )
        self.port = _free_port()
        app = create_virtual_mcu_app(self.core)
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error")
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


class _InProcZeroLatencyTransport(DeviceTransport):
    protocol_name = "inproc-sim"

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
            device_id="inproc-bench",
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
            latency_ms=0.05,
        )

    async def send_emergency_stop(self, reason: str = "") -> bool:
        return True


async def run_workload(
    *,
    label: str,
    event_count: int,
    transport_protocol: str,
    mcu_port: int | None = None,
    pace_ms: float = 0.0,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        cfg = json.loads((ROOT / "configs" / "example_config.json").read_text(encoding="utf-8"))
        cfg["safety"]["max_simultaneous_moving_servos"] = 8
        cfg["safety"]["power_budget_enabled"] = False
        cfg["safety"]["default_cooldown_ms"] = 0
        cfg["safety"]["max_commands_per_second_per_servo"] = 50.0
        cfg["safety"]["max_commands_per_second_global"] = 200.0
        for s in cfg["servos"]:
            s["cooldown_ms"] = 0
            s["max_queue_size"] = 32
        for r in cfg["rules"]:
            r["cooldown_ms"] = 0
            r["hold_duration_ms"] = 0
            r["return_angle"] = None
            for act in r.get("actions", []):
                act["hold_duration_ms"] = 0
                act["return_angle"] = None
                act["delay_ms"] = 0
        if transport_protocol in ("http", "websocket") and mcu_port:
            cfg["transport"]["protocol"] = transport_protocol
            cfg["transport"]["host"] = "127.0.0.1"
            cfg["transport"]["port"] = mcu_port
            cfg["transport"]["auth_token"] = "bench-token"

        cfg_path = tmp_dir / "bench_cfg.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        repo = SQLiteRepository(db_path=tmp_dir / "bench.db")
        cm = ConfigManager(config_path=cfg_path, repository=repo)
        await cm.load()
        transport = None if transport_protocol in ("http", "websocket") else _InProcZeroLatencyTransport(cm.config.transport)
        coord = PipelineCoordinator(config_manager=cm, repository=repo, transport=transport)
        await coord.start()

        proc = psutil.Process(os.getpid())
        proc.cpu_percent(interval=None)
        rss_start_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

        gifts = [
            ("5655", "Rose", True),
            ("5487", "Finger Heart", True),
            ("5827", "Ice Cream Cone", True),
            ("7032", "Galaxy", False),
        ]

        t0 = time.perf_counter()
        try:
            for idx in range(event_count):
                gid, gname, streakable = gifts[idx % 4]
                ev = coord.normalizer.normalize_dict(
                    {
                        "event_type": "gift",
                        "user_id": f"bench_u_{idx % 40}",
                        "username": f"bench_u_{idx % 40}",
                        "gift_id": gid,
                        "gift_name": gname,
                        "repeat_count": 5 if gid == "5487" else 1,
                        "streakable": streakable,
                        "repeat_end": True,
                        "streak_id": f"b-{idx}",
                    },
                    source_mode=SourceMode.SIMULATION,
                )
                assert ev is not None
                await coord.ingest_event(ev)
                if pace_ms > 0:
                    await asyncio.sleep(pace_ms / 1000.0)
                elif idx % 25 == 0:
                    await asyncio.sleep(0)

            ingest_elapsed_s = time.perf_counter() - t0
            await coord.servo_manager.wait_idle(timeout_s=10.0)
            total_elapsed_s = time.perf_counter() - t0
            cpu_pct = round(proc.cpu_percent(interval=None), 2)
            rss_end_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
            snap = coord.metrics.snapshot(
                current_queue_depth=coord.servo_manager.total_queue_depth(),
                scheduled_delayed=coord._scheduled_delayed_count,
            )
            recon = snap["command_reconciliation"]
            if not recon["reconciled"]:
                raise RuntimeError(f"Benchmark {label} failed command accounting reconciliation: {recon}")
            return {
                "label": label,
                "transport_mode": f"real_localhost_{transport_protocol}_to_virtual_mcu"
                if transport_protocol in ("http", "websocket")
                else "in_process_pipeline_saturation",
                "event_count": event_count,
                "pace_ms": pace_ms,
                "ingest_elapsed_s": round(ingest_elapsed_s, 4),
                "total_elapsed_s": round(total_elapsed_s, 4),
                "ingest_throughput_eps": round(event_count / max(0.0001, ingest_elapsed_s), 1),
                "rss_start_mb": rss_start_mb,
                "rss_end_mb": rss_end_mb,
                "rss_delta_mb": round(rss_end_mb - rss_start_mb, 2),
                "cpu_percent_sampled": cpu_pct,
                "counters": snap["counters"],
                "command_reconciliation": recon,
                "latencies": snap["latencies"],
            }
        finally:
            await coord.stop()


async def main() -> None:
    mcu = _LocalMcuThread(latency_ms=0)
    mcu.start()
    try:
        results = []
        # Steady-rate real localhost HTTP & WebSocket latency benchmarks (realistic 100 events/s cadence)
        results.append(
            await run_workload(
                label="http_steady_100",
                event_count=100,
                transport_protocol="http",
                mcu_port=mcu.port,
                pace_ms=10.0,
            )
        )
        results.append(
            await run_workload(
                label="ws_steady_100",
                event_count=100,
                transport_protocol="websocket",
                mcu_port=mcu.port,
                pace_ms=10.0,
            )
        )
        # Real localhost HTTP burst benchmarks (100 & 1,000 events)
        results.append(
            await run_workload(
                label="http_burst_100",
                event_count=100,
                transport_protocol="http",
                mcu_port=mcu.port,
            )
        )
        results.append(
            await run_workload(
                label="http_burst_1000",
                event_count=1000,
                transport_protocol="http",
                mcu_port=mcu.port,
            )
        )
        # High-volume software pipeline saturation benchmarks (100, 1,000, and 10,000 events)
        for n in (100, 1000, 10000):
            results.append(
                await run_workload(
                    label=f"pipeline_load_{n}",
                    event_count=n,
                    transport_protocol="inproc",
                )
            )
    finally:
        mcu.stop()

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python": platform.python_version(),
            "os": f"{platform.system()} {platform.release()}",
            "cpu_count_logical": os.cpu_count(),
        },
        "disclaimer": (
            "All benchmark metrics were measured on local simulated workloads. "
            "They measure LivePulse software processing and localhost network loop latency, "
            "NOT live TikTok network propagation or physical mechanical servo travel time."
        ),
        "workloads": results,
    }

    out_dir = ROOT / "benchmarks" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "latest_benchmark.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Benchmark report saved to {out_file}")
    for w in results:
        e2e = w["latencies"]["end_to_end_software"]
        norm = w["latencies"]["normalization"]
        rule = w["latencies"]["rule_evaluation"]
        rec = w["command_reconciliation"]
        print(
            f"[{w['label']}] events={w['event_count']} eps={w['ingest_throughput_eps']} "
            f"created={rec['created']} ack={rec['breakdown']['acknowledged']} "
            f"safety_rej={rec['breakdown']['rejected_safety']} drop={rec['breakdown']['dropped_queue']} "
            f"repl={rec['breakdown']['replaced']} coal={rec['breakdown']['coalesced']} "
            f"unacct={rec['unaccounted']} "
            f"norm_p50={norm['p50_ms']}ms rule_p50={rule['p50_ms']}ms "
            f"e2e_p50={e2e['p50_ms']}ms e2e_p95={e2e['p95_ms']}ms e2e_p99={e2e['p99_ms']}ms "
            f"peak_q={w['counters']['peak_queue_depth']} rss_delta={w['rss_delta_mb']}MB"
        )


if __name__ == "__main__":
    asyncio.run(main())
