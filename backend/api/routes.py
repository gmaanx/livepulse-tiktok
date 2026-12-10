"""FastAPI REST & WebSocket routes for LivePulse backend."""

from __future__ import annotations

from typing import Any, Optional

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from backend.errors import is_local_or_private_host
from backend.models.config import AppConfig
from backend.models.rules import Rule
from backend.pipeline.coordinator import PipelineCoordinator

router = APIRouter()


def _coord(request: Request) -> PipelineCoordinator:
    return request.app.state.coordinator


class LiveConnectRequest(BaseModel):
    username: str = Field(..., min_length=1)


class ManualServoRequest(BaseModel):
    target_angle: float = Field(..., ge=0.0, le=180.0)
    movement_duration_ms: int = Field(default=400, ge=50, le=30000)
    hold_duration_ms: int = Field(default=0, ge=0, le=60000)
    return_angle: Optional[float] = Field(default=None, ge=0.0, le=180.0)


class EmergencyStopRequest(BaseModel):
    reason: str = Field(default="Operator triggered emergency stop")


class ResetStopRequest(BaseModel):
    move_to_safe: Optional[bool] = None


class RuleTestRequest(BaseModel):
    rule: Rule
    sample_event: dict[str, Any]


class SimStreakRequest(BaseModel):
    username: str = "sim_gifter"
    gift_id: str = "5487"
    gift_name: str = "Finger Heart"
    diamond_count: int = 5
    total_repeats: int = Field(default=5, ge=1, le=500)
    interval_ms: int = Field(default=120, ge=0, le=5000)
    include_duplicate: bool = False
    include_out_of_order: bool = False
    interrupt_without_end: bool = False


class SimBurstRequest(BaseModel):
    count: int = Field(default=50, ge=1, le=5000)
    event_type: str = "gift"
    duplicate_ratio: float = Field(default=0.1, ge=0.0, le=0.9)


class SimDuplicateRequest(BaseModel):
    payload: dict[str, Any]
    copies: int = Field(default=3, ge=2, le=20)


class SimulatorFaultRequest(BaseModel):
    disconnect: Optional[bool] = None
    packet_loss_rate: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    ack_delay_ms: Optional[int] = Field(default=None, ge=0, le=10000)
    movement_latency_ms: Optional[int] = Field(default=None, ge=0, le=5000)
    error_rate: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    reset_all: bool = False


class ConfigBackupRequest(BaseModel):
    label: str = Field(default="Manual operator backup", min_length=1, max_length=120)


# --- Health, Overview & Diagnostics ---

@router.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    coord = _coord(request)
    recon = coord.metrics.reconciliation(
        current_queue_depth=coord.servo_manager.total_queue_depth(),
        scheduled_delayed=coord._scheduled_delayed_count,
    )
    return {
        "status": "ok",
        "mode": coord.supervisor.active_mode.value,
        "device_connected": coord.supervisor.transport.is_connected,
        "emergency_stopped": coord.safety.emergency_stopped,
        "commands_reconciled": recon["reconciled"],
    }


@router.get("/api/overview")
async def get_overview(request: Request) -> dict[str, Any]:
    return _coord(request).full_snapshot()


@router.get("/api/diagnostics")
async def get_diagnostics(request: Request) -> dict[str, Any]:
    return await _coord(request).run_diagnostics()


# --- Live TikTok & Device Connection ---

@router.post("/api/tiktok/connect")
async def connect_tiktok(body: LiveConnectRequest, request: Request) -> dict[str, Any]:
    coord = _coord(request)
    try:
        # Persist username into config without restarting
        cfg = coord.config_manager.config
        if cfg.tiktok.username != body.username.strip().lstrip("@"):
            updated_tiktok = cfg.tiktok.model_copy(update={"username": body.username.strip().lstrip("@")})
            await coord.config_manager.update_config(cfg.model_copy(update={"tiktok": updated_tiktok}))
        status = await coord.supervisor.start_live(body.username)
        return {"status": "connecting", "tiktok": status.model_dump(mode="json")}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/tiktok/disconnect")
async def disconnect_tiktok(request: Request) -> dict[str, Any]:
    coord = _coord(request)
    status = await coord.supervisor.stop_live(switch_to_simulation=True)
    return {"status": "disconnected", "tiktok": status.model_dump(mode="json")}


@router.post("/api/device/heartbeat")
async def device_heartbeat(request: Request) -> dict[str, Any]:
    coord = _coord(request)
    status = await coord.supervisor.force_heartbeat()
    return status.model_dump(mode="json")


# --- Servo Controls & Safety ---

@router.get("/api/servos")
async def list_servos(request: Request) -> list[dict[str, Any]]:
    coord = _coord(request)
    return [s.model_dump(mode="json") for s in coord.servo_manager.snapshots()]


@router.post("/api/servos/{channel}/manual")
async def manual_move_servo(
    channel: int,
    body: ManualServoRequest,
    request: Request,
) -> dict[str, Any]:
    if not (1 <= channel <= 8):
        raise HTTPException(status_code=400, detail="Servo channel must be between 1 and 8")
    coord = _coord(request)
    cmd, outcome = coord.servo_manager.submit_manual(
        channel=channel,
        target_angle=body.target_angle,
        movement_duration_ms=body.movement_duration_ms,
        hold_duration_ms=body.hold_duration_ms,
        return_angle=body.return_angle,
    )
    if not outcome.accepted:
        raise HTTPException(status_code=422, detail=outcome.reason)
    return {
        "command_id": cmd.command_id,
        "channel": channel,
        "status": outcome.status.value,
        "reason": outcome.reason,
    }


@router.post("/api/safety/estop")
async def trigger_estop(body: EmergencyStopRequest, request: Request) -> dict[str, Any]:
    return await _coord(request).emergency_stop(body.reason)


@router.post("/api/safety/reset")
async def reset_estop(body: ResetStopRequest, request: Request) -> dict[str, Any]:
    return await _coord(request).reset_emergency_stop(move_to_safe=body.move_to_safe)


# --- Rules CRUD, Validation, Testing ---

@router.get("/api/rules")
async def list_rules(request: Request) -> list[dict[str, Any]]:
    return [r.model_dump(mode="json") for r in _coord(request).config_manager.config.rules]


@router.post("/api/rules")
async def create_or_update_rule(rule: Rule, request: Request) -> dict[str, Any]:
    coord = _coord(request)
    try:
        saved = await coord.config_manager.upsert_rule(rule)
        return saved.model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/api/rules/{rule_id}")
async def update_rule(rule_id: str, rule: Rule, request: Request) -> dict[str, Any]:
    coord = _coord(request)
    rule_with_id = rule.model_copy(update={"id": rule_id})
    try:
        saved = await coord.config_manager.upsert_rule(rule_with_id)
        return saved.model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/api/rules/{rule_id}/toggle")
async def toggle_rule(rule_id: str, request: Request) -> dict[str, Any]:
    coord = _coord(request)
    rules = coord.config_manager.config.rules
    target = next((r for r in rules if r.id == rule_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found")
    toggled = target.model_copy(update={"enabled": not target.enabled})
    try:
        saved = await coord.config_manager.upsert_rule(toggled)
        return saved.model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/api/rules/{rule_id}")
async def delete_rule(rule_id: str, request: Request) -> dict[str, Any]:
    deleted = await _coord(request).config_manager.delete_rule(rule_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found")
    return {"deleted": True, "id": rule_id}


@router.post("/api/rules/validate")
async def validate_rule(rule: Rule, request: Request) -> dict[str, Any]:
    res = _coord(request).config_manager.validate_rule_against_config(rule)
    return res.model_dump(mode="json")


@router.post("/api/rules/test")
async def test_rule(body: RuleTestRequest, request: Request) -> dict[str, Any]:
    return _coord(request).dry_run_rule(body.rule, body.sample_event)


# --- Configuration, Backup & Restore (Hot Reload + Secret Masking) ---

@router.get("/api/config")
async def get_config(
    request: Request,
    include_secrets: bool = Query(default=False),
) -> dict[str, Any]:
    return _coord(request).config_manager.export_json(include_secrets=include_secrets)


@router.put("/api/config")
async def update_config(body: AppConfig, request: Request) -> dict[str, Any]:
    try:
        await _coord(request).config_manager.update_config(body)
        return _coord(request).config_manager.export_json(include_secrets=False)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/config/import")
async def import_config(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    try:
        await _coord(request).config_manager.replace_from_dict(payload)
        return _coord(request).config_manager.export_json(include_secrets=False)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/config/backups")
async def list_config_backups(request: Request) -> list[dict[str, Any]]:
    return await _coord(request).config_manager.list_backups()


@router.post("/api/config/backups")
async def create_config_backup(body: ConfigBackupRequest, request: Request) -> dict[str, Any]:
    backup_id = await _coord(request).config_manager.create_backup(body.label)
    return {"id": backup_id, "label": body.label}


@router.post("/api/config/restore/{backup_id}")
async def restore_config_backup(backup_id: int, request: Request) -> dict[str, Any]:
    try:
        await _coord(request).config_manager.restore_backup(backup_id)
        return _coord(request).config_manager.export_json(include_secrets=False)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# --- Event & Command Monitor ---

@router.get("/api/events")
async def list_events(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    event_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    channel: Optional[int] = Query(default=None, ge=1, le=8),
    search: Optional[str] = Query(default=None),
) -> list[dict[str, Any]]:
    coord = _coord(request)
    return await coord.repository.query_event_logs(
        limit=limit,
        event_type=event_type,
        status=status,
        channel=channel,
        search=search,
    )


@router.get("/api/commands")
async def list_commands(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return await _coord(request).repository.query_command_logs(limit=limit)


# --- Simulation Laboratory ---

@router.post("/api/sim/event")
async def sim_single_event(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    coord = _coord(request)
    try:
        coord.ensure_simulation_allowed()
        ev = await coord.simulator.emit_single_event(payload)
        return {"simulated": True, "event_id": ev.event_id, "event_type": ev.event_type.value}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/sim/streak")
async def sim_gift_streak(body: SimStreakRequest, request: Request) -> dict[str, Any]:
    coord = _coord(request)
    try:
        coord.ensure_simulation_allowed()
        events = await coord.simulator.emit_gift_streak(**body.model_dump())
        return {"simulated": True, "packets_emitted": len(events), "total_repeats": body.total_repeats}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/sim/simultaneous")
async def sim_simultaneous(request: Request) -> dict[str, Any]:
    coord = _coord(request)
    try:
        coord.ensure_simulation_allowed()
        events = await coord.simulator.emit_simultaneous_all_channels()
        return {"simulated": True, "events_emitted": len(events)}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/sim/burst")
async def sim_burst(body: SimBurstRequest, request: Request) -> dict[str, Any]:
    coord = _coord(request)
    try:
        coord.ensure_simulation_allowed()
        res = await coord.simulator.emit_burst(
            count=body.count,
            event_type=body.event_type,
            duplicate_ratio=body.duplicate_ratio,
        )
        return {"simulated": True, **res}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/sim/duplicate")
async def sim_duplicate(body: SimDuplicateRequest, request: Request) -> dict[str, Any]:
    coord = _coord(request)
    try:
        coord.ensure_simulation_allowed()
        ev = coord.normalizer.normalize_dict(body.payload)
        if ev is None:
            raise HTTPException(status_code=422, detail="Invalid event payload")
        results = []
        for _ in range(body.copies):
            results.append(await coord.ingest_event(ev))
        return {"simulated": True, "copies_sent": body.copies, "outcomes": results}
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/sim/mcu-faults")
async def proxy_virtual_mcu_faults(body: SimulatorFaultRequest, request: Request) -> dict[str, Any]:
    """Convenience proxy forwarding fault-injection controls to a local-network Virtual MCU only."""
    coord = _coord(request)
    tcfg = coord.config_manager.config.transport
    if not is_local_or_private_host(tcfg.host):
        raise HTTPException(
            status_code=403,
            detail=f"Fault-injection proxy is restricted to loopback/LAN hosts (blocked host: {tcfg.host}).",
        )
    url = f"http://{tcfg.host}:{tcfg.port}/api/v1/sim/faults"
    headers = {"X-LivePulse-Token": tcfg.auth_token} if tcfg.auth_token else {}
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.post(url, json=body.model_dump(exclude_none=True), headers=headers)
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Could not reach Virtual MCU fault-injection API at {url}. "
                f"Verify the Virtual Microcontroller simulator is running on port {tcfg.port} ({exc})."
            ),
        ) from exc


# --- Real-time Dashboard WebSocket ---

@router.websocket("/ws/telemetry")
async def telemetry_websocket(websocket: WebSocket) -> None:
    coord: PipelineCoordinator = websocket.app.state.coordinator
    await coord.broadcaster.register(websocket)
    try:
        while True:
            # Keep socket alive; ignore client pings or refresh requests
            msg = await websocket.receive_text()
            if msg == "refresh":
                coord.broadcaster.mark_dirty()
    except WebSocketDisconnect:
        coord.broadcaster.unregister(websocket)
    except Exception:
        coord.broadcaster.unregister(websocket)
