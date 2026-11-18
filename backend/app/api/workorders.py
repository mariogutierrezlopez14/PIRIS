"""Rutas REST de órdenes de trabajo (FR 4.1–4.3 / §6.2).

Roles: crear → MANAGER · iniciar / guardar / completar → TECHNICIAN (+ X-Technician-Id).
Errores: 404 si no existe · 409 si la transición no es válida o la alerta ya tiene OT abierta.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.deps import current_technician, get_db, require_role
from app.workorders import TransitionError

router = APIRouter(prefix="/api/v1", tags=["órdenes de trabajo"])

WO_SELECT = """
    SELECT w.*,
           t.name AS technician_name,
           t.specialty AS technician_specialty,
           a.priority AS alert_priority,
           a.failure_mode AS alert_failure_mode,
           a.score AS alert_score
    FROM work_orders w
    JOIN technicians t ON t.id = w.technician_id
    JOIN alerts a ON a.id = w.alert_id
"""


class WorkOrderAssign(BaseModel):
    technician_id: str
    instructions: Optional[str] = None


class WorkOrderCreate(WorkOrderAssign):
    alert_id: int


class WorkOrderDraft(BaseModel):
    actions: Optional[str] = None
    components: Optional[str] = None
    observations: Optional[str] = None


class WorkOrderComplete(BaseModel):
    actions: str = Field(..., min_length=1, description="Acciones realizadas por el técnico")
    components: Optional[str] = Field(None, description="Componentes sustituidos o ajustados")
    observations: Optional[str] = Field(None, description="Observaciones adicionales")


async def _run(coro):
    """Traduce las excepciones del gestor a códigos HTTP (§6.2)."""
    try:
        return await coro
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except TransitionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/work-orders")
async def list_work_orders(
    status: Optional[str] = Query(None, description="ASSIGNED, IN_PROGRESS, IN_VERIFICATION, REOPENED, CLOSED"),
    technician_id: Optional[str] = Query(None),
    asset_id: Optional[str] = Query(None),
    db=Depends(get_db),
):
    """Listado de órdenes de trabajo con datos de técnico y alerta (§6.2)."""
    filters = {"w.status": status, "w.technician_id": technician_id, "w.asset_id": asset_id}
    clauses, args = [], []
    for col, val in filters.items():
        if val is not None:
            args.append(val)
            clauses.append(f"{col} = ${len(args)}")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    async with db.pool.acquire() as con:
        rows = await con.fetch(f"{WO_SELECT} {where} ORDER BY w.created_at DESC", *args)
    return [dict(r) for r in rows]


@router.get("/work-orders/{wo_id}")
async def get_work_order(wo_id: int, db=Depends(get_db)):
    async with db.pool.acquire() as con:
        row = await con.fetchrow(f"{WO_SELECT} WHERE w.id = $1", wo_id)
    if row is None:
        raise HTTPException(404, f"Orden de trabajo {wo_id} no encontrada")
    return dict(row)


@router.post("/alerts/{alert_id}/work-orders", status_code=201, dependencies=[require_role("MANAGER")])
async def create_for_alert(alert_id: int, body: WorkOrderAssign, request: Request, db=Depends(get_db)):
    """Ruta del contrato §6.2: crea la OT de una alerta."""
    return await _run(request.app.state.workorders.create(alert_id, body.technician_id, body.instructions))


@router.post("/work-orders", status_code=201, dependencies=[require_role("MANAGER")])
async def create_work_order(body: WorkOrderCreate, request: Request, db=Depends(get_db)):
    """Equivalente con alert_id en el cuerpo."""
    return await _run(request.app.state.workorders.create(body.alert_id, body.technician_id, body.instructions))


@router.post("/work-orders/{wo_id}/start")
async def start_work_order(wo_id: int, request: Request, db=Depends(get_db),
                           technician_id: str = Depends(current_technician)):
    return await _run(request.app.state.workorders.start(wo_id))


@router.post("/work-orders/{wo_id}/save")
async def save_work_order(wo_id: int, body: WorkOrderDraft, request: Request, db=Depends(get_db),
                          technician_id: str = Depends(current_technician)):
    return await _run(request.app.state.workorders.save(wo_id, body.actions, body.components, body.observations))


@router.post("/work-orders/{wo_id}/complete")
async def complete_work_order(wo_id: int, body: WorkOrderComplete, request: Request, db=Depends(get_db),
                              technician_id: str = Depends(current_technician)):
    """Registra la reparación e inicia la verificación automática (§8.8)."""
    return await _run(request.app.state.workorders.complete(wo_id, body.actions, body.components, body.observations))
