"""Dependencias comunes de las rutas: roles (§6.2) y acceso a la BD.

Roles: el frontend envía `X-Role: OPERATOR|MANAGER|TECHNICIAN` (y `X-Technician-Id` si es técnico).
No es seguridad real: sirve para que el flujo de roles sea coherente. 403 si no corresponde.

Uso en una ruta:
    @router.post("/algo", dependencies=[require_role("MANAGER")])
    async def algo(...): ...

    @router.post("/work-orders/{id}/start")
    async def start(id: int, technician_id: str = Depends(current_technician)): ...
"""
from __future__ import annotations

from fastapi import Depends, Header, HTTPException, Request

ROLES = {"OPERATOR", "MANAGER", "TECHNICIAN"}


def require_role(*allowed: str):
    allowed_set = {r.upper() for r in allowed}

    async def check(x_role: str | None = Header(default=None)) -> str:
        role = (x_role or "").upper()
        if role not in ROLES:
            raise HTTPException(403, "Falta la cabecera X-Role (OPERATOR | MANAGER | TECHNICIAN)")
        if role not in allowed_set:
            raise HTTPException(403, f"Rol {role} no autorizado; se requiere {' o '.join(sorted(allowed_set))}")
        return role

    return Depends(check)


async def current_technician(x_role: str | None = Header(default=None),
                             x_technician_id: str | None = Header(default=None)) -> str:
    if (x_role or "").upper() != "TECHNICIAN":
        raise HTTPException(403, "Se requiere el rol TECHNICIAN")
    if not x_technician_id:
        raise HTTPException(403, "Falta la cabecera X-Technician-Id")
    return x_technician_id


def get_db(request: Request):
    """La BD es obligatoria para esta ruta: 503 si el backend arrancó sin DATABASE_URL."""
    db = request.app.state.db
    if db is None:
        raise HTTPException(503, "Base de datos no disponible")
    return db
