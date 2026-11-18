"""Gestor de Órdenes de Trabajo y Verificación Post-Reparación (FR 4.1–4.3 / §8.8)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

log = logging.getLogger("piris.workorders")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TransitionError(ValueError):
    """Transición de estado no permitida (la API responde 409, §6.2)."""


class WorkOrderManager:
    def __init__(self, db: Any, hub: Any, twin: Any, alerts: Any, kb: Dict[str, Any],
                 clock: Callable[[], datetime] = utcnow):
        self.db = db
        self.hub = hub
        self.twin = twin
        self.alerts = alerts
        self.kb = kb
        self.clock = clock                       # inyectable en los tests (§11)
        # OTs actualmente en ventana de verificación: asset_id -> dict WorkOrder
        self.verifying: Dict[str, Dict[str, Any]] = {}
        self.verify_window_s: float = float(twin.tm.get("verification_window_s", 120))
        self.min_valid_evals: int = int(twin.tm.get("verification_min_evals", 10))
        self.tech_names = {t["id"]: t["name"] for t in kb.get("technicians", [])}

    async def load_verifying(self) -> None:
        """Recarga en memoria las OTs que estuvieran en IN_VERIFICATION al reiniciar."""
        if not self.db or not getattr(self.db, "pool", None):
            return
        async with self.db.pool.acquire() as con:
            rows = await con.fetch("SELECT * FROM work_orders WHERE status = 'IN_VERIFICATION'")
        for r in rows:
            wo = self._with_name(dict(r))
            self.verifying[wo["asset_id"]] = wo

    def _with_name(self, wo: Dict[str, Any]) -> Dict[str, Any]:
        wo.setdefault("technician_name", self.tech_names.get(wo.get("technician_id")))
        return wo

    async def _load(self, con, wo_id: int) -> Dict[str, Any]:
        row = await con.fetchrow("SELECT * FROM work_orders WHERE id = $1", wo_id)
        if row is None:
            raise LookupError(f"Orden de trabajo {wo_id} no encontrada")
        return dict(row)

    async def _broadcast_alert(self, alert: Optional[Dict[str, Any]]) -> None:
        if alert:
            await self.hub.broadcast({"type": "alert", "action": "updated", "alert": alert})

    # ---------------------------------------------------------------- transiciones
    async def create(self, alert_id: int, technician_id: str, instructions: Optional[str] = None) -> Dict[str, Any]:
        """Crea una OT para una alerta abierta y pasa la alerta a IN_PROGRESS (§8.8)."""
        if technician_id not in self.tech_names:
            raise LookupError(f"Técnico {technician_id} no encontrado")

        async with self.db.pool.acquire() as con, con.transaction():
            alert_row = await con.fetchrow("SELECT * FROM alerts WHERE id = $1", alert_id)
            if alert_row is None:
                raise LookupError(f"Alerta {alert_id} no encontrada")
            alert = dict(alert_row)
            if alert["status"] not in ("ACTIVE", "IN_PROGRESS"):
                raise TransitionError(f"La alerta {alert_id} no está abierta (estado: {alert['status']})")

            existing = await con.fetchrow(
                "SELECT id FROM work_orders WHERE alert_id = $1 AND status <> 'CLOSED'", alert_id
            )
            if existing is not None:
                raise TransitionError(f"Ya existe una orden de trabajo abierta (#{existing['id']}) para la alerta {alert_id}")

            diag_snapshot = alert.get("diagnosis") or {}
            final_instructions = instructions or diag_snapshot.get("action") or "Inspeccionar activo"

            wo_row = await con.fetchrow(
                """INSERT INTO work_orders (
                    alert_id, asset_id, technician_id, status, instructions, diagnosis_snapshot
                ) VALUES ($1, $2, $3, 'ASSIGNED', $4, $5) RETURNING *""",
                alert_id,
                alert["asset_id"],
                technician_id,
                final_instructions,
                diag_snapshot,
            )
            await con.execute(
                "UPDATE alerts SET status = 'IN_PROGRESS', updated_at = now() WHERE id = $1",
                alert_id,
            )
            await con.execute(
                "INSERT INTO alert_events (alert_id, kind, detail) VALUES ($1, 'STATUS_CHANGED', $2)",
                alert_id,
                {"status": "IN_PROGRESS", "work_order_id": wo_row["id"]},
            )

        # Sincronizar caché en memoria de AlertManager
        key = (alert["asset_id"], alert["category"], alert.get("sensor_id"))
        cached = self.alerts.open.get(key)
        if cached is not None:
            cached["status"] = "IN_PROGRESS"
        await self._broadcast_alert(cached or {**alert, "status": "IN_PROGRESS"})

        wo = self._with_name(dict(wo_row))
        await self.hub.broadcast({"type": "work_order", "action": "created", "work_order": wo})
        log.info("OT #%s creada para alerta #%s (%s) -> Técnico %s", wo["id"], alert_id, alert["asset_id"], technician_id)
        return wo

    async def start(self, wo_id: int) -> Dict[str, Any]:
        """Inicia la ejecución de una OT (ASSIGNED/REOPENED -> IN_PROGRESS) y activa mantenimiento."""
        async with self.db.pool.acquire() as con:
            wo = await self._load(con, wo_id)
            if wo["status"] not in ("ASSIGNED", "REOPENED"):
                raise TransitionError(f"{wo['status']} → IN_PROGRESS no permitido")
            updated = await con.fetchrow(
                """UPDATE work_orders
                   SET status = 'IN_PROGRESS', started_at = COALESCE(started_at, now())
                   WHERE id = $1 RETURNING *""",
                wo_id,
            )

        wo = self._with_name(dict(updated))
        # State-Based Alarming: inhibir nuevas alertas mientras el técnico trabaja en el activo
        self.twin.in_maintenance.add(wo["asset_id"])
        await self.hub.broadcast({"type": "work_order", "action": "updated", "work_order": wo})
        log.info("OT #%s iniciada en %s (activo puesto en mantenimiento)", wo_id, wo["asset_id"])
        return wo

    async def save(self, wo_id: int, actions: Optional[str], components: Optional[str],
                   observations: Optional[str]) -> Dict[str, Any]:
        """Guarda el borrador del parte sin cambiar el estado (UC-4.2 A1)."""
        async with self.db.pool.acquire() as con:
            wo = await self._load(con, wo_id)
            if wo["status"] != "IN_PROGRESS":
                raise TransitionError(f"Solo se puede guardar el borrador de una OT IN_PROGRESS (actual: {wo['status']})")
            updated = await con.fetchrow(
                """UPDATE work_orders SET actions = $2, components = $3, observations = $4
                   WHERE id = $1 RETURNING *""",
                wo_id, actions, components, observations,
            )
        wo = self._with_name(dict(updated))
        await self.hub.broadcast({"type": "work_order", "action": "updated", "work_order": wo})
        return wo

    async def complete(
        self, wo_id: int, actions: str, components: Optional[str] = None, observations: Optional[str] = None
    ) -> Dict[str, Any]:
        """Registra el parte técnico (IN_PROGRESS -> IN_VERIFICATION) y arranca la verificación."""
        async with self.db.pool.acquire() as con:
            wo = await self._load(con, wo_id)
            if wo["status"] != "IN_PROGRESS":
                raise TransitionError(f"{wo['status']} → IN_VERIFICATION no permitido")

            verification = {
                "started_at": self.clock().isoformat(),
                "window_s": self.verify_window_s,
                "min_evaluations": self.min_valid_evals,
                "elapsed_s": 0.0,
                "evaluations": 0,
                "result": None,
                "reason": None,
            }
            updated = await con.fetchrow(
                """UPDATE work_orders
                   SET status = 'IN_VERIFICATION',
                       actions = $2,
                       components = $3,
                       observations = $4,
                       completed_at = now(),
                       verification = $5
                   WHERE id = $1 RETURNING *""",
                wo_id,
                actions,
                components,
                observations,
                verification,
            )

        wo = self._with_name(dict(updated))
        # Sale de mantenimiento y la verificación se hace SOLO con datos nuevos (§8.8):
        # sin esto, la ventana y la persistencia del detector arrastran la anomalía anterior.
        self.twin.in_maintenance.discard(wo["asset_id"])
        self.twin.restart_asset(wo["asset_id"])
        self.verifying[wo["asset_id"]] = wo
        await self.hub.broadcast({"type": "work_order", "action": "updated", "work_order": wo})
        log.info("OT #%s completada en %s -> verificación de %ss", wo_id, wo["asset_id"], self.verify_window_s)
        return wo

    # ---------------------------------------------------------------- verificación
    async def on_evaluation(self, ev: Any) -> None:
        """Cada 5 s: decide si la OT en IN_VERIFICATION se reabre, se cierra o sigue (§8.8)."""
        wo = self.verifying.get(ev.asset_id)
        if wo is None:
            return

        verif = dict(wo.get("verification") or {})
        started = datetime.fromisoformat(verif["started_at"])
        verif["elapsed_s"] = round((self.clock() - started).total_seconds(), 1)

        # Caso A: reaparece la anomalía confirmada -> REOPENED («Reparación insuficiente»)
        if ev.status == "OK" and ev.confirmed:
            verif["result"] = "FAILED"
            verif["reason"] = f"Reparación insuficiente: la anomalía persiste (HI={ev.hi:.2f})"
            await self._reopen_work_order(wo, verif)
            return

        if ev.status == "OK":
            verif["evaluations"] = int(verif.get("evaluations", 0)) + 1

        # Caso B: ventana cumplida con suficientes evaluaciones válidas -> CLOSED
        if verif["elapsed_s"] >= self.verify_window_s and verif["evaluations"] >= self.min_valid_evals:
            verif["result"] = "PASSED"
            verif["reason"] = "Operación nominal verificada durante toda la ventana"
            await self._close_work_order(wo, verif)
            return

        # Caso C: sigue verificando -> actualizar progreso (el frontend muestra la cuenta atrás)
        wo["verification"] = verif
        if self.db and getattr(self.db, "pool", None):
            async with self.db.pool.acquire() as con:
                await con.execute("UPDATE work_orders SET verification = $2 WHERE id = $1", wo["id"], verif)
        await self.hub.broadcast({"type": "work_order", "action": "updated", "work_order": wo})

    async def _close_work_order(self, wo: Dict[str, Any], verif: Dict[str, Any]) -> None:
        """Cierra definitivamente la OT, su alerta asociada y las alertas hijas en cascada."""
        self.verifying.pop(wo["asset_id"], None)
        wo["status"] = "CLOSED"
        wo["verification"] = verif
        closed_alerts = []

        if self.db and getattr(self.db, "pool", None):
            async with self.db.pool.acquire() as con, con.transaction():
                await con.execute(
                    """UPDATE work_orders
                       SET status = 'CLOSED', closed_at = now(), verification = $2
                       WHERE id = $1""",
                    wo["id"],
                    verif,
                )
                # Cerrar alerta principal y secundarias anidadas
                closed_alerts = await con.fetch(
                    """UPDATE alerts
                       SET status = 'CLOSED', updated_at = now(), closed_at = now()
                       WHERE (id = $1 OR parent_alert_id = $1) AND status IN ('ACTIVE', 'IN_PROGRESS')
                       RETURNING *""",
                    wo["alert_id"],
                )
                for a in closed_alerts:
                    await con.execute(
                        "INSERT INTO alert_events (alert_id, kind, detail) VALUES ($1, 'STATUS_CHANGED', $2)",
                        a["id"],
                        {"status": "CLOSED", "work_order_id": wo["id"]},
                    )
                    key = (a["asset_id"], a["category"], a.get("sensor_id"))
                    self.alerts.open.pop(key, None)

        for a in closed_alerts:
            await self._broadcast_alert(dict(a))
        await self.hub.broadcast({"type": "work_order", "action": "closed", "work_order": wo})
        log.info("OT #%s CERRADA tras verificación correcta en %s", wo["id"], wo["asset_id"])

    async def _reopen_work_order(self, wo: Dict[str, Any], verif: Dict[str, Any]) -> None:
        """Reabre la OT. La alerta sigue IN_PROGRESS y se marca recurrente (máquina de estados §8.7)."""
        self.verifying.pop(wo["asset_id"], None)
        wo["status"] = "REOPENED"
        wo["reopen_count"] = int(wo.get("reopen_count") or 0) + 1
        wo["verification"] = verif
        alert = None

        if self.db and getattr(self.db, "pool", None):
            async with self.db.pool.acquire() as con, con.transaction():
                await con.execute(
                    """UPDATE work_orders
                       SET status = 'REOPENED', reopen_count = $2, verification = $3
                       WHERE id = $1""",
                    wo["id"],
                    wo["reopen_count"],
                    verif,
                )
                alert_row = await con.fetchrow(
                    """UPDATE alerts
                       SET status = 'IN_PROGRESS', recurrent = TRUE, updated_at = now()
                       WHERE id = $1 RETURNING *""",
                    wo["alert_id"],
                )
                await con.execute(
                    "INSERT INTO alert_events (alert_id, kind, detail) VALUES ($1, 'STATUS_CHANGED', $2)",
                    wo["alert_id"],
                    {"status": "IN_PROGRESS", "recurrent": True, "reopened_wo_id": wo["id"]},
                )
                if alert_row:
                    alert = dict(alert_row)
                    key = (alert["asset_id"], alert["category"], alert.get("sensor_id"))
                    cached = self.alerts.open.get(key)
                    if cached is not None:              # mantener la caché (con sus deviations)
                        cached.update(status="IN_PROGRESS", recurrent=True)
                        alert = cached
                    else:
                        self.alerts.open[key] = alert

        await self._broadcast_alert(alert)
        await self.hub.broadcast({"type": "work_order", "action": "reopened", "work_order": wo})
        log.warning("OT #%s REABIERTA en %s (intento #%s)", wo["id"], wo["asset_id"], wo["reopen_count"])
