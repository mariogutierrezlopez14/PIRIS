"""Rutas REST de alertas y técnicos (FR 3.1–3.2 / §6.2)."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.deps import get_db

router = APIRouter(prefix="/api/v1", tags=["alertas"])


@router.get("/alerts")
async def list_alerts(
    status: Literal["open", "all"] = Query("open", description="Filtrar por abiertas (ACTIVE/IN_PROGRESS) o todas"),
    include_secondary: bool = Query(True, description="Incluir alertas secundarias (cascada)"),
    db=Depends(get_db),
):
    """Lista de alertas ordenadas por score descendente (§6.2)."""
    clauses = []
    if status == "open":
        clauses.append("status IN ('ACTIVE', 'IN_PROGRESS')")
    if not include_secondary:
        clauses.append("parent_alert_id IS NULL")

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"SELECT * FROM alerts {where} ORDER BY score DESC, created_at DESC"

    async with db.pool.acquire() as con:
        rows = await con.fetch(query)
    return [dict(r) for r in rows]


@router.get("/alerts/{alert_id}")
async def alert_detail(alert_id: int, db=Depends(get_db)):
    """Detalle completo de una alerta + historial de eventos + alertas hijas (§6.2)."""
    async with db.pool.acquire() as con:
        row = await con.fetchrow("SELECT * FROM alerts WHERE id = $1", alert_id)
        if row is None:
            raise HTTPException(404, f"Alerta {alert_id} no encontrada")

        events = await con.fetch(
            "SELECT id, ts, kind, detail FROM alert_events WHERE alert_id = $1 ORDER BY ts ASC, id ASC",
            alert_id,
        )
        children = await con.fetch(
            "SELECT * FROM alerts WHERE parent_alert_id = $1 ORDER BY score DESC",
            alert_id,
        )

    out = dict(row)
    out["events"] = [dict(e) for e in events]
    out["children"] = [dict(c) for c in children]
    return out


@router.get("/technicians")
async def list_technicians(request: Request):
    """Lista de técnicos disponibles y especialidades (§6.2)."""
    kb = request.app.state.kb
    specialties = kb.get("specialties", {})
    return [
        {**t, "specialty_name": specialties.get(t["specialty"], t["specialty"])}
        for t in kb.get("technicians", [])
    ]