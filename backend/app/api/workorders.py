"""Rutas REST de órdenes de trabajo (FR 4.1–4.3 / §6.3)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.deps import get_db

router = APIRouter(prefix="/api/v1", tags=["órdenes de trabajo"])


class WorkOrderCreate(BaseModel):
    alert_id: int
    technician_id: str
    instructions: Optional[str] = None


class WorkOrderComplete(BaseModel):
    actions: str = Field(..., min_length=1, description="Acciones realizadas por el técnico")
    components: Optional[str] = Field(None, description="Componentes sustituidos o ajustados")
    observations: Optional[str] = Field(None, description="Observaciones adicionales")


@router.get("/work-orders")
async def list_work_orders(
    status: Optional[str] = Query(None, description="Filtrar por estado (ASSIGNED, IN_PROGRESS, IN_VERIFICATION, REOPENED, CLOSED)"),
    db=Depends(get_db),
):
    """Listado de órdenes de trabajo con datos de técnico y alerta (§6.3)."""
    where = "WHERE w.status = $1" if status else ""
    query = f"""
        SELECT w.*,
               t.name AS technician_name,
               t.specialty AS technician_specialty,
               a.priority AS alert_priority,
               a.failure_mode AS alert_failure_mode,
               a.score AS alert_score
        FROM work_orders w
        JOIN technicians t ON t.id = w.technician_id
        JOIN alerts a ON a.id = w.alert_id
        {where}
        ORDER BY w.created_at DESC
    """
    async with db.pool.acquire() as con:
        rows = await (con.fetch(query, status) if status else con.fetch(query))
    return [dict(r) for r in rows]


@router.post("/work-orders", status_code=201)
async def create_work_order(body: WorkOrderCreate, request: Request, db=Depends(get_db)):
    """Crea una orden de trabajo para una alerta abierta (§6.3)."""
    try:
        return await request.app.state.workorders.create(
            alert_id=body.alert_id,
            technician_id=body.technician_id,
            instructions=body.instructions,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/work-orders/{wo_id}/start")
async def start_work_order(wo_id: int, request: Request, db=Depends(get_db)):
    """Inicia la ejecución de una orden de trabajo (§6.3)."""
    try:
        return await request.app.state.workorders.start(wo_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/work-orders/{wo_id}/complete")
async def complete_work_order(wo_id: int, body: WorkOrderComplete, request: Request, db=Depends(get_db)):
    """Registra la reparación e inicia la verificación automática de 120 s (§6.3)."""
    try:
        return await request.app.state.workorders.complete(
            wo_id=wo_id,
            actions=body.actions,
            components=body.components,
            observations=body.observations,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))