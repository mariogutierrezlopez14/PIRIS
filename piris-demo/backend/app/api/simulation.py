"""Rutas de simulación (FR 6.1 / 6.2): catálogo, inyección, reparación, reset y KPIs."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.api.deps import require_role
from app.simulation import RAMP_S, ScenarioError, validate_injection

router = APIRouter(prefix="/api/v1/simulation", tags=["simulación"])


class InjectRequest(BaseModel):
    scenario: str
    asset_id: str
    sensor_id: str | None = None
    ramp_s: float = RAMP_S["default"]


@router.get("/scenarios")
async def scenarios(request: Request):
    return {"ramp_s": RAMP_S, "scenarios": request.app.state.sim_catalog}


@router.post("/inject", status_code=202, dependencies=[require_role("MANAGER")])
async def inject(req: InjectRequest, request: Request):
    st = request.app.state
    try:
        validate_injection(st.sim_catalog, st.twin.cfg, req.scenario, req.asset_id, req.sensor_id, req.ramp_s)
    except ScenarioError as exc:
        raise HTTPException(400, str(exc)) from exc
    sent = await _sim_command(request, {"action": "inject", **req.model_dump()})
    run = await st.sim_tracker.on_inject(req.scenario, req.asset_id, req.sensor_id, req.ramp_s)
    return sent | {"run": run}


@router.post("/repair/{asset_id}", status_code=202, dependencies=[require_role("MANAGER")])
async def repair(asset_id: str, request: Request):
    if asset_id not in request.app.state.twin.assets:
        raise HTTPException(404, f"Activo {asset_id} no encontrado")
    sent = await _sim_command(request, {"action": "repair", "asset_id": asset_id})
    request.app.state.sim_tracker.on_repair(asset_id)
    return sent


@router.post("/reset", status_code=202, dependencies=[require_role("MANAGER")])
async def reset(request: Request):
    sent = await _sim_command(request, {"action": "reset"})
    request.app.state.sim_tracker.on_reset()
    return sent


@router.get("/runs")
async def runs(request: Request, limit: int = Query(50, ge=1, le=500)):
    return await request.app.state.sim_tracker.list_runs(limit)


async def _sim_command(request: Request, cmd: dict) -> dict:
    mqtt = request.app.state.mqtt
    if mqtt is None:
        raise HTTPException(503, "MQTT no disponible")
    await mqtt.publish("sim/control", json.dumps(cmd), qos=1)
    return {"sent": cmd}
