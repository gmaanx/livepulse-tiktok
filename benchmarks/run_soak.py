"""
Reproducible long-running soak test harness for LivePulse (smoke, 1-hour, 8-hour, 12-hour).

Exercises the full local pipeline against the standalone Virtual Microcontroller over real
localhost TCP (HTTP or WebSocket) with realistic mixed TikTok event streams (single gifts,
multi-packet gift streaks, duplicate packets, likes, comments, follows, shares) and periodic
recoverable fault injection.

Samples memory RSS (MB), CPU %, active queue depth, event processing latency (p50/p95/p99),
SQLite database growth (KB), connection stability, and closed-form command reconciliation.

Usage examples:
  # 30-second smoke test (default):
  python benchmarks/run_soak.py --preset smoke

  # 1-hour soak test:
  python benchmarks/run_soak.py --preset 1h

  # 8-hour soak test:
  python benchmarks/run_soak.py --preset 8h

  # 12-hour soak test:
  python benchmarks/run_soak.py --preset 12h

  # Custom duration & WebSocket transport:
  python benchmarks/run_soak.py --duration-seconds 300 --transport websocket --rate-eps 15
"""

from __future__ import annotations

import argparse
import asyncio
import gc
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
from backend.pipeline.coordinator import PipelineCoordinator
from backend.storage.repository import SQLiteRepository
from simulator.virtual_mcu import VirtualMicrocontrollerCore, create_virtual_mcu_app

PRESET_DURATIONS_S: dict[str, int] = {
    "smoke": 30,
    "1h": 3600,
    "8h": 28800,
    "12h": 43200,
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _LocalMcuThread:
    def __init__(self, latency_ms: int = 8) -> None:
        self.core = VirtualMicrocontrollerCore(
            device_id="soak-virtual-mcu",
            auth_token="soak-token",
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


async def run_soak(
    *,
    preset: str,
    duration_seconds: float,
    rate_eps: float,
    transport_protocol: str,
    sample_interval_s: float,
    inject_faults: bool,
    output_path: Path,
) -> dict[str, Any]:
    mcu = _LocalMcuThread(latency_ms=5)
    mcu.start()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        cfg = json.loads((ROOT / "configs" / "example_config.json").read_text(encoding="utf-8"))
        cfg["transport"]["protocol"] = transport_protocol
        cfg["transport"]["host"] = "127.0.0.1"
        cfg["transport"]["port"] = mcu.port
        cfg["transport"]["auth_token"] = "soak-token"
        cfg["transport"]["heartbeat_interval_ms"] = 1000
        cfg["transport"]["timeout_ms"] = 1000
        cfg["transport"]["device_supports_idempotency"] = True
        cfg["safety"]["default_cooldown_ms"] = 100
        for s in cfg["servos"]:
            s["cooldown_ms"] = 100
            s["max_queue_size"] = 16
        for r in cfg["rules"]:
            r["cooldown_ms"] = 100
            r["hold_duration_ms"] = 50
            for act in r.get("actions", []):
                act["hold_duration_ms"] = 50
                act["delay_ms"] = min(act.get("delay_ms", 0), 100)

        cfg_path = tmp_dir / "soak_cfg.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        repo = SQLiteRepository(db_path=tmp_dir / "soak.db", db_retention_rows=2000)
        cm = ConfigManager(config_path=cfg_path, repository=repo)
        await cm.load()
        coord = PipelineCoordinator(config_manager=cm, repository=repo)
        await coord.start()

        proc = psutil.Process(os.getpid())
        gc.collect()
        proc.cpu_percent(interval=None)
        rss_start_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

        samples: list[dict[str, Any]] = []
        fault_cycles = 0
        recovery_successes = 0
        seq = 0
        start_mono = time.monotonic()
        end_mono = start_mono + duration_seconds
        next_sample = start_mono + sample_interval_s
        fault_interval = max(12.0, duration_seconds / 3.0) if duration_seconds < 120 else 600.0
        next_fault = start_mono + fault_interval
        fault_active_until: float | None = None
        period_s = 1.0 / max(0.5, rate_eps)

        gifts = [
            ("5655", "Rose", True),
            ("5487", "Finger Heart", True),
            ("5827", "Ice Cream Cone", True),
            ("7032", "Galaxy", False),
        ]

        try:
            while True:
                now = time.monotonic()
                if now >= end_mono:
                    break

                # Periodic recoverable fault injection (brief 1.5s disconnect)
                if inject_faults:
                    if fault_active_until is None and now >= next_fault and (end_mono - now) > 5.0:
                        fault_cycles += 1
                        mcu.core.faults.disconnected = True
                        await coord.supervisor.force_heartbeat()
                        fault_active_until = now + 1.5
                        next_fault = now + fault_interval
                    elif fault_active_until is not None and now >= fault_active_until:
                        mcu.core.faults.disconnected = False
                        st = await coord.supervisor.force_heartbeat()
                        if st.connected:
                            recovery_successes += 1
                        fault_active_until = None

                # Emit realistic mixed TikTok event workload
                bucket = seq % 10
                if bucket in (0, 1, 2):
                    gid, gname, streakable = gifts[seq % 4]
                    ev = coord.normalizer.normalize_dict(
                        {
                            "event_type": "gift",
                            "user_id": f"soak_u_{seq % 60}",
                            "username": f"soak_u_{seq % 60}",
                            "gift_id": gid,
                            "gift_name": gname,
                            "repeat_count": 5 if gid == "5487" else 1,
                            "streakable": streakable,
                            "repeat_end": True,
                            "streak_id": f"soak-g-{seq}",
                        },
                        source_mode=SourceMode.SIMULATION,
                    )
                    if ev is not None:
                        await coord.ingest_event(ev)
                        # Inject 10% duplicate packet test
                        if seq % 10 == 0:
                            await coord.ingest_event(ev)
                elif bucket == 3:
                    # 3-packet gift streak
                    sid = f"soak-streak-{seq}"
                    for rep in (1, 2, 3):
                        sev = coord.normalizer.normalize_dict(
                            {
                                "event_type": "gift",
                                "user_id": f"soak_st_{seq % 30}",
                                "username": f"soak_st_{seq % 30}",
                                "gift_id": "5487",
                                "gift_name": "Finger Heart",
                                "repeat_count": rep,
                                "streakable": True,
                                "repeat_end": rep == 3,
                                "streak_id": sid,
                            },
                            source_mode=SourceMode.SIMULATION,
                        )
                        if sev is not None:
                            await coord.ingest_event(sev)
                elif bucket in (4, 5):
                    ev = coord.normalizer.normalize_dict(
                        {"event_type": "like", "user_id": f"lk_{seq % 50}", "username": f"lk_{seq % 50}", "like_count": 10},
                        source_mode=SourceMode.SIMULATION,
                    )
                    if ev is not None:
                        await coord.ingest_event(ev)
                elif bucket == 6:
                    ev = coord.normalizer.normalize_dict(
                        {"event_type": "comment", "user_id": f"cm_{seq % 50}", "username": f"cm_{seq % 50}", "comment": "wave please!"},
                        source_mode=SourceMode.SIMULATION,
                    )
                    if ev is not None:
                        await coord.ingest_event(ev)
                elif bucket == 7:
                    ev = coord.normalizer.normalize_dict(
                        {"event_type": "follow", "user_id": f"fl_{seq % 50}", "username": f"fl_{seq % 50}"},
                        source_mode=SourceMode.SIMULATION,
                    )
                    if ev is not None:
                        await coord.ingest_event(ev)
                else:
                    ev = coord.normalizer.normalize_dict(
                        {"event_type": "share", "user_id": f"sh_{seq % 50}", "username": f"sh_{seq % 50}"},
                        source_mode=SourceMode.SIMULATION,
                    )
                    if ev is not None:
                        await coord.ingest_event(ev)

                seq += 1

                if now >= next_sample:
                    await repo.flush()
                    snap = coord.metrics.snapshot(
                        current_queue_depth=coord.servo_manager.total_queue_depth(),
                        scheduled_delayed=coord._scheduled_delayed_count,
                    )
                    rss_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
                    cpu_pct = round(proc.cpu_percent(interval=None), 2)
                    samples.append(
                        {
                            "elapsed_s": round(now - start_mono, 1),
                            "rss_mb": rss_mb,
                            "cpu_percent": cpu_pct,
                            "queue_depth": snap["counters"]["current_queue_depth"],
                            "peak_queue_depth": snap["counters"]["peak_queue_depth"],
                            "db_size_kb": round(repo.stats["db_size_bytes"] / 1024.0, 2),
                            "db_errors": repo.stats["db_errors"],
                            "events_received": snap["counters"]["events_received"],
                            "commands_created": snap["command_reconciliation"]["created"],
                            "commands_acknowledged": snap["command_reconciliation"]["breakdown"]["acknowledged"],
                            "unaccounted": snap["command_reconciliation"]["unaccounted"],
                            "device_connected": coord.supervisor.transport.is_connected,
                            "active_streaks": coord.streak_processor.active_streak_count(),
                            "e2e_p95_ms": snap["latencies"]["end_to_end_software"]["p95_ms"],
                        }
                    )
                    next_sample = now + sample_interval_s

                await asyncio.sleep(period_s)

            # Ensure any injected fault is cleared and queues drain cleanly
            if fault_active_until is not None:
                mcu.core.faults.disconnected = False
                st = await coord.supervisor.force_heartbeat()
                if st.connected:
                    recovery_successes += 1

            await coord.servo_manager.wait_idle(timeout_s=10.0)
            await asyncio.sleep(0.25)
            await repo.flush(force_prune=True)

            actual_duration_s = round(time.monotonic() - start_mono, 2)
            gc.collect()
            rss_end_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
            rss_peak_mb = max([rss_start_mb, rss_end_mb, *(s["rss_mb"] for s in samples)])
            avg_cpu_pct = (
                round(sum(s["cpu_percent"] for s in samples) / len(samples), 2)
                if samples
                else round(proc.cpu_percent(interval=None), 2)
            )

            final_snap = coord.metrics.snapshot(
                current_queue_depth=coord.servo_manager.total_queue_depth(),
                scheduled_delayed=coord._scheduled_delayed_count,
            )
            recon = final_snap["command_reconciliation"]

            report = {
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "preset": preset,
                "configured_duration_seconds": duration_seconds,
                "actual_duration_seconds": actual_duration_s,
                "rate_eps": rate_eps,
                "transport_protocol": transport_protocol,
                "inject_faults": inject_faults,
                "environment": {
                    "python": platform.python_version(),
                    "os": f"{platform.system()} {platform.release()}",
                    "cpu_count_logical": os.cpu_count(),
                },
                "disclaimer": (
                    f"Measured locally over {actual_duration_s}s against the Virtual Microcontroller ({transport_protocol.upper()}). "
                    "Do NOT extrapolate smoke test results to 8h/12h physical hardware or live TikTok endurance without running the full soak preset."
                ),
                "summary": {
                    "rss_start_mb": rss_start_mb,
                    "rss_peak_mb": rss_peak_mb,
                    "rss_end_mb": rss_end_mb,
                    "rss_delta_mb": round(rss_end_mb - rss_start_mb, 2),
                    "avg_cpu_percent": avg_cpu_pct,
                    "final_db_size_kb": round(repo.stats["db_size_bytes"] / 1024.0, 2),
                    "db_errors": repo.stats["db_errors"],
                    "fault_cycles_injected": fault_cycles,
                    "fault_recoveries_verified": recovery_successes,
                    "peak_queue_depth": final_snap["counters"]["peak_queue_depth"],
                    "active_streaks_at_end": coord.streak_processor.active_streak_count(),
                    "commands_reconciled": recon["reconciled"],
                    "unaccounted_commands": recon["unaccounted"],
                },
                "counters": final_snap["counters"],
                "command_reconciliation": recon,
                "latencies": final_snap["latencies"],
                "samples": samples,
            }

            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(f"Soak report saved to {output_path}")
            print(
                f"[soak:{preset}] duration={actual_duration_s}s events={final_snap['counters']['events_received']} "
                f"created={recon['created']} ack={recon['breakdown']['acknowledged']} unacct={recon['unaccounted']} "
                f"rss={rss_start_mb}->{rss_end_mb}MB (peak {rss_peak_mb}MB) avg_cpu={avg_cpu_pct}% "
                f"db={report['summary']['final_db_size_kb']}KB faults={recovery_successes}/{fault_cycles} "
                f"e2e_p50={final_snap['latencies']['end_to_end_software']['p50_ms']}ms "
                f"e2e_p95={final_snap['latencies']['end_to_end_software']['p95_ms']}ms "
                f"e2e_p99={final_snap['latencies']['end_to_end_software']['p99_ms']}ms"
            )
            if not recon["reconciled"]:
                raise RuntimeError(f"Soak test failed command reconciliation: {recon}")
            return report
        finally:
            await coord.stop()
            mcu.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="LivePulse reproducible soak test runner (smoke, 1h, 8h, 12h)")
    parser.add_argument("--preset", choices=list(PRESET_DURATIONS_S.keys()), default="smoke")
    parser.add_argument("--duration-seconds", type=float, default=None, help="Override preset duration in seconds")
    parser.add_argument("--rate-eps", type=float, default=12.0, help="Target simulated event rate (events/sec)")
    parser.add_argument("--transport", choices=["http", "websocket"], default="http")
    parser.add_argument("--sample-interval-seconds", type=float, default=None)
    parser.add_argument("--no-faults", action="store_true", help="Disable periodic disconnect fault injection")
    parser.add_argument("--output", type=str, default=None)
    args = parser.parse_args()

    duration_s = args.duration_seconds if args.duration_seconds is not None else float(PRESET_DURATIONS_S[args.preset])
    sample_interval = (
        args.sample_interval_seconds
        if args.sample_interval_seconds is not None
        else (5.0 if duration_s <= 120 else 30.0)
    )
    out_path = Path(args.output) if args.output else (ROOT / "benchmarks" / "results" / f"soak_{args.preset}.json")

    asyncio.run(
        run_soak(
            preset=args.preset,
            duration_seconds=duration_s,
            rate_eps=args.rate_eps,
            transport_protocol=args.transport,
            sample_interval_s=sample_interval,
            inject_faults=not args.no_faults,
            output_path=out_path,
        )
    )


if __name__ == "__main__":
    main()
