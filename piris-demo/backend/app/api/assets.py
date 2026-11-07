"""Rutas del gemelo digital (FR 1.1–1.3): layout, snapshot, ficha del activo e histórico."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.deps import get_db

router = APIRouter(prefix="/api/v1", tags=["gemelo digital"])


@router.get("/plant/layout")
async def plant_layout(request: Request):
    return request.app.state.twin.layout()


@router.get("/assets/state")
async def assets_state(request: Request):
    return request.app.state.twin.snapshot()


@router.get("/assets/{asset_id}")
async def asset_detail(asset_id: str, request: Request):
    """Configuración + estado + evaluación + sensores + alertas abiertas + OT + cambios de estado (UC-1.3)."""
    twin, db = request.app.state.twin, request.app.state.db
    if asset_id not in twin.assets:
        raise HTTPException(404, f"Activo {asset_id} no encontrado")
    out = {"asset_id": asset_id, "config": twin.asset_config(asset_id), **twin.asset_view(asset_id),
           "alerts": [], "work_orders": [], "state_history": []}
    if db is not None:
        out["alerts"] = await db.open_alerts(asset_id)
        out["work_orders"] = await db.work_orders_of(asset_id)
        out["state_history"] = await db.state_history(asset_id)
    return out


@router.get("/assets/{asset_id}/telemetry")
async def asset_telemetry(asset_id: str, request: Request,
                          variable: str = Query(..., description="p. ej. flow"),
                          minutes: int = Query(15, ge=1, le=1440),
                          bucket_s: int = Query(5, ge=1, le=3600),
                          db=Depends(get_db)):
    """Histórico agregado con time_bucket: [{"bucket", "avg", "min", "max"}]."""
    twin = request.app.state.twin
    if asset_id not in twin.assets:
        raise HTTPException(404, f"Activo {asset_id} no encontrado")
    if variable not in twin.variables[asset_id]:
        raise HTTPException(404, f"{asset_id} no tiene la variable {variable}")
    return await db.telemetry_history(f"{asset_id}-{variable}", minutes, bucket_s)
