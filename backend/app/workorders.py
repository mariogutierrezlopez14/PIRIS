"""Gestor de Órdenes de Trabajo y Verificación Post-Reparación (FR 4.1–4.3 / §8.8)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

log = logging.getLogger("piris.workorders")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WorkOrderManager:
    def __init__(self, db: Any, hub: Any, twin: Any, alerts: Any, kb: Dict[str, Any]):
        self.db = db
        self.hub = hub
        self.twin = twin
        self.alerts = alerts
        self.kb = kb
        # OTs actualmente en ventana de verificación de 120 s: asset_id -> dict WorkOrder
        self.verifying: Dict[str, Dict[str, Any]] = {}
        self.verify_window_s: float = float(twin.tm.get("verification_window_s", 120))

    async def load_verifying(self) -> None:
        """Recarga en memoria las OTs que estuvieran en IN_VERIFICATION al reiniciar."""
        if not self.db or not getattr(self.db, "pool", None):
            return
        async with self.db.pool.acquire() as con:
            rows = await con.fetch("SELECT * FROM work_orders WHERE status = 'IN_VERIFICATION'")
        for r in rows:
            wo = dict(r)
            self.verifying[wo["asset_id"]] = wo

    async def create(self, alert_id: int, technician_id: str, instructions: Optional[str] = None) -> Dict[str, Any]:
        """Crea una OT para una alerta abierta y pasa la alerta a IN_PROGRESS (§8.8)."""
        tech = next((t for t in self.kb.get("technicians", []) if t["id"] == technician_id), None)
        if tech is None:
            raise ValueError(f"Técnico {technician_id} no encontrado")

        async with self.db.pool.acquire() as con, con.transaction():
            alert_row = await con.fetchrow("SELECT * FROM alerts WHERE id = $1", alert_id)
            if alert_row is None:
                raise LookupError(f"Alerta {alert_id} no encontrada")
            alert = dict(alert_row)
            if alert["status"] not in ("ACTIVE", "IN_PROGRESS"):
                raise ValueError(f"La alerta {alert_id} no está abierta (estado: {alert['status']})")

            existing = await con.fetchrow(
                "SELECT id FROM work_orders WHERE alert_id = $1 AND status <> 'CLOSED'", alert_id
            )
            if existing is not None:
                raise ValueError(f"Ya existe una orden de trabajo abierta (#{existing['id']}) para la alerta {alert_id}")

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
        if key in self.alerts.open:
            self.alerts.open[key]["status"] = "IN_PROGRESS"

        wo = dict(wo_row)
        wo["technician_name"] = tech["name"]
        await self.hub.broadcast({"type": "work_order", "action": "created", "work_order": wo})
        log.info("OT #%s creada para alerta #%s (%s) -> Técnico %s", wo["id"], alert_id, alert["asset_id"], technician_id)
        return wo

    async def start(self, wo_id: int) -> Dict[str, Any]:
        """Inicia la ejecución de una OT (ASSIGNED/REOPENED -> IN_PROGRESS) y activa mantenimiento."""
        async with self.db.pool.acquire() as con:
            row = await con.fetchrow("SELECT * FROM work_orders WHERE id = $1", wo_id)
            if row is None:
                raise LookupError(f"Orden de trabajo {wo_id} no encontrada")
            wo = dict(row)
            if wo["status"] not in ("ASSIGNED", "REOPENED"):
                raise ValueError(f"No se puede iniciar una OT en estado {wo['status']}")

            updated = await con.fetchrow(
                """UPDATE work_orders
                   SET status = 'IN_PROGRESS', started_at = COALESCE(started_at, now())
                   WHERE id = $1 RETURNING *""",
                wo_id,
            )

        wo = dict(updated)
        # State-Based Alarming: inhibir nuevas alertas mientras el técnico trabaja en el activo
        self.twin.in_maintenance.add(wo["asset_id"])
        await self.hub.broadcast({"type": "work_order", "action": "updated", "work_order": wo})
        log.info("OT #%s iniciada en %s (activo puesto en mantenimiento)", wo_id, wo["asset_id"])
        return wo

    async def complete(
        self, wo_id: int, actions: str, components: Optional[str] = None, observations: Optional[str] = None
    ) -> Dict[str, Any]:
        """Registra el parte técnico (IN_PROGRESS -> IN_VERIFICATION) y arranca los 120 s de prueba."""
        async with self.db.pool.acquire() as con:
            row = await con.fetchrow("SELECT * FROM work_orders WHERE id = $1", wo_id)
            if row is None:
                raise LookupError(f"Orden de trabajo {wo_id} no encontrada")
            wo = dict(row)
            if wo["status"] != "IN_PROGRESS":
                raise ValueError(f"La OT debe estar IN_PROGRESS para completarse (actual: {wo['status']})")

            verification = {
                "started_at": utcnow().isoformat(),
                "window_s": self.verify_window_s,
                "elapsed_s": 0.0,
                "evaluations": 0,
                "result": "PENDING",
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

        wo = dict(updated)
        # Retirar de mantenimiento para observar comportamiento real en planta
        self.twin.in_maintenance.discard(wo["asset_id"])
        self.verifying[wo["asset_id"]] = wo
        await self.hub.broadcast({"type": "work_order", "action": "updated", "work_order": wo})
        log.info("OT #%s completada en %s -> iniciando verificación de %ss", wo_id, wo["asset_id"], self.verify_window_s)
        return wo

    async def on_evaluation(self, ev: Any) -> None:
        """Evalúa cada 5 s las OTs en IN_VERIFICATION (§8.8)."""
        wo = self.verifying.get(ev.asset_id)
        if wo is None or ev.status != "OK":
            return

        verif = dict(wo.get("verification") or {})
        eval_period = float(self.twin.tm.get("eval_period_s", 5))
        verif["evaluations"] = int(verif.get("evaluations", 0)) + 1
        verif["elapsed_s"] = round(float(verif.get("elapsed_s", 0.0)) + eval_period, 1)

        # Caso A: Reaparece anomalía confirmada durante la ventana -> REOPENED
        if ev.confirmed:
            verif["result"] = "FAILED"
            verif["reason"] = f"Anomalía persistente tras reparación (HI={ev.hi:.2f})"
            await self._reopen_work_order(wo, verif)
            return

        # Caso B: Se cumple la ventana de 120 s sin anomalías -> CLOSED
        if verif["elapsed_s"] >= self.verify_window_s:
            verif["result"] = "PASSED"
            verif["reason"] = "Operación nominal verificada durante toda la ventana"
            await self._close_work_order(wo, verif)
            return

        # Caso C: Sigue verificando -> actualizar progreso
        wo["verification"] = verif
        if self.db and getattr(self.db, "pool", None):
            async with self.db.pool.acquire() as con:
                await con.execute("UPDATE work_orders SET verification = $2 WHERE id = $1", wo["id"], verif)

    async def _close_work_order(self, wo: Dict[str, Any], verif: Dict[str, Any]) -> None:
        """Cierra definitivamente la OT, su alerta asociada y las alertas hijas en cascada."""
        self.verifying.pop(wo["asset_id"], None)
        wo["status"] = "CLOSED"
        wo["verification"] = verif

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
                       RETURNING id, asset_id, category, sensor_id""",
                    wo["alert_id"],
                )
                for a in closed_alerts:
                    await con.execute(
                        "INSERT INTO alert_events (alert_id, kind, detail) VALUES ($1, 'STATUS_CHANGED', $2)",
                        a["id"],
                        {"status": "CLOSED", "work_order_id": wo["id"]},
                    )
                    key = (a["asset_id"], a["category"], a["sensor_id"])
                    self.alerts.open.pop(key, None)

        await self.hub.broadcast({"type": "work_order", "action": "closed", "work_order": wo})
        log.info("OT #%s CERRADA tras verificación exitosa en %s", wo["id"], wo["asset_id"])

    async def _reopen_work_order(self, wo: Dict[str, Any], verif: Dict[str, Any]) -> None:
        """Reabre la OT y marca la alerta como ACTIVE y recurrente."""
        self.verifying.pop(wo["asset_id"], None)
        wo["status"] = "REOPENED"
        wo["reopen_count"] = int(wo.get("reopen_count", 0)) + 1
        wo["verification"] = verif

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
                       SET status = 'ACTIVE', recurrent = TRUE, updated_at = now()
                       WHERE id = $1 RETURNING *""",
                    wo["alert_id"],
                )
                await con.execute(
                    "INSERT INTO alert_events (alert_id, kind, detail) VALUES ($1, 'STATUS_CHANGED', $2)",
                    wo["alert_id"],
                    {"status": "ACTIVE", "recurrent": True, "reopened_wo_id": wo["id"]},
                )
                if alert_row:
                    a = dict(alert_row)
                    key = (a["asset_id"], a["category"], a.get("sensor_id"))
                    self.alerts.open[key] = a

        await self.hub.broadcast({"type": "work_order", "action": "reopened", "work_order": wo})
        log.warning("OT #%s REABIERTA en %s (intento #%s)", wo["id"], wo["asset_id"], wo["reopen_count"])