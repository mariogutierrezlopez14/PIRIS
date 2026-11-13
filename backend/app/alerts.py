"""Gestor de Alertas y Triaje Inteligente PIRIS (FR 3.1 / FR 3.2 / §8.7).

Implementa deduplicación (ISA-18.2), supresión por estado, priorización RPN,
gestión de cascada y alertas de instrumentación.
"""
from __future__ import annotations

import logging
from collections import defaultdict, deque
from typing import Any, Dict, Optional, Tuple

from app.diagnosis import Diagnoser
from app.scoring import priority, upstream

log = logging.getLogger("piris.alerts")


class AlertManager:
    def __init__(self, db: Any, hub: Any, twin: Any, kb: Dict[str, Any], graph: Any):
        self.db = db
        self.hub = hub
        self.twin = twin
        self.kb = kb
        self.graph = graph

        # Caché de alertas abiertas en memoria: (asset_id, category, sensor_id|None) -> dict Alert
        self.open: Dict[Tuple[str, str, Optional[str]], Dict[str, Any]] = {}

        # Detección de Chattering: registro de los últimos 60 s de evaluaciones brutas
        self.chattering_history: Dict[str, deque] = defaultdict(lambda: deque(maxlen=20))
        self.shelved_logged: set[str] = set()

        # Diagnosadores Bayesianos (pgmpy) inicializados por tipo de activo
        self.diagnosers = {
            "PUMP": Diagnoser("PUMP", twin.variables["P-01"], kb),
            "CNC": Diagnoser("CNC", twin.variables["CNC-01"], kb),
        }

    async def on_evaluation(self, ev: Any) -> None:
        """Procesa la evaluación periódica de un activo mecánico (cada 5 s) — §8.7."""
        if ev.status != "OK":
            return

        key = (ev.asset_id, "MECHANICAL", None)
        alert = self.open.get(key)
        asset_type = self.twin.assets[ev.asset_id]["type"]

        # 1. Chattering: Comprobar estabilidad de la anomalía bruta en los últimos 60 s
        chattering = self._update_chattering(ev.asset_id, ev.t, ev.raw_anomalous)

        # 2. Despeje Automático: Si la anomalía no está confirmada (6 ev. normales) y había alerta ACTIVE
        if not ev.confirmed:
            if alert and alert.get("status") == "ACTIVE":
                await self._set_status(alert, "CLEARED")
            return

        # 3. State-Based Alarming: Si el activo está en mantenimiento, se inhiben nuevas alertas
        if ev.asset_id in self.twin.in_maintenance:
            if alert is None and ev.asset_id not in self.shelved_logged:
                log.info("Alerta suprimida por mantenimiento (State-Based) en %s", ev.asset_id)
                await self._log_event(None, "SHELVED", {"asset_id": ev.asset_id})
                self.shelved_logged.add(ev.asset_id)
            return

        # Si sale de mantenimiento, limpiar la bandera de registro shelved
        self.shelved_logged.discard(ev.asset_id)

        # 4. Diagnóstico Prescriptivo mediante Red Bayesiana (pgmpy)
        symptoms = {v: data["symptom"] for v, data in ev.deviations.items()}
        dg = self.diagnosers[asset_type].diagnose(symptoms)

        # 5. Gestión de Cascada (Alertas Secundarias)
        # Si el modo diagnosticado tiene candidato a secundario y hay una alerta primaria abierta aguas arriba
        parent_alert = None
        if self._is_secondary_candidate(dg.get("failure_mode")):
            for up_asset in upstream(self.graph, ev.asset_id):
                up_key = (up_asset, "MECHANICAL", None)
                up_alert = self.open.get(up_key)
                if up_alert and up_alert.get("parent_alert_id") is None:
                    parent_alert = up_alert
                    break

        # 6. Cálculo Dinámico de Prioridad y Score RPN
        pr = priority(
            dg["S"],
            dg["O"],
            dg["D"],
            ev.asset_id,
            self.graph,
            ev.hi,
            self.twin.cfg["priority_thresholds"],
        )

        fields = {
            "asset_id": ev.asset_id,
            "sensor_id": None,
            "category": "MECHANICAL",
            "status": "ACTIVE" if alert is None else alert["status"],
            "priority": pr["priority"],
            "score": pr["score"],
            "failure_mode": dg["failure_mode"],
            "s": dg["S"],
            "o": dg["O"],
            "d": dg["D"],
            "criticality": pr["criticality"],
            "impact_factor": pr["impact_factor"],
            "hi": ev.hi,
            "eta_s": ev.eta_s,
            "eta_variable": ev.eta_variable,
            "diagnosis": dg,
            "affected_assets": pr["affected_assets"],
            "parent_alert_id": parent_alert["id"] if parent_alert else None,
            "chattering": chattering,
            "recurrent": alert.get("recurrent", False) if alert else False,
            "deviations": ev.deviations,
        }

        # 7. Deduplicación ISA-18.2 e Inserción / Actualización
        if alert is None:
            alert = await self._create(key, fields)
            # Solo notifica vía WebSocket (toast) si es primaria y relevante
            if parent_alert is None and pr["priority"] != "INFO":
                await self.hub.broadcast({"type": "alert", "action": "created", "alert": alert})
        else:
            changes = self._diff(alert, fields)
            await self._update(alert, fields, changes)
            await self.hub.broadcast({"type": "alert", "action": "updated", "alert": alert})

    async def on_quality_event(self, ev: Dict[str, Any]) -> None:
        """Procesa eventos de calidad de datos (SENSOR / COMMUNICATION) — §8.7."""
        cat = "COMMUNICATION" if ev.get("code") == "COMM_LOSS" else "SENSOR"
        sensor_id = None if cat == "COMMUNICATION" else ev.get("sensor_id")
        key = (ev["asset_id"], cat, sensor_id)
        alert = self.open.get(key)

        if ev.get("kind") == "FAULT":
            if alert is None:
                kb_mode = next(
                    (m for m in self.kb["failure_modes"] if m["code"] == ev.get("code")),
                    {"S": 4, "O": 4, "D": 3, "action": "Revisar instrumento", "specialty": "INSTR"},
                )
                fields = {
                    "asset_id": ev["asset_id"],
                    "sensor_id": sensor_id,
                    "category": cat,
                    "status": "ACTIVE",
                    "priority": "WARNING" if cat == "COMMUNICATION" else "INFO",
                    "score": float(kb_mode["S"] * kb_mode["O"] * kb_mode["D"]),
                    "failure_mode": ev.get("code"),
                    "s": kb_mode["S"],
                    "o": kb_mode["O"],
                    "d": kb_mode["D"],
                    "criticality": self.twin.assets[ev["asset_id"]]["criticality"],
                    "impact_factor": 1.0,
                    "hi": 1.0,
                    "affected_assets": [],
                    "parent_alert_id": None,
                    "diagnosis": {
                        "identified": True,
                        "failure_mode": ev.get("code"),
                        "name": f"Incidencia de instrumentación: {ev.get('code')}",
                        "confidence": 1.0,
                        "action": kb_mode["action"],
                        "specialty": kb_mode["specialty"],
                    },
                    "deviations": {},
                }
                alert = await self._create(key, fields)
                await self.hub.broadcast({"type": "alert", "action": "created", "alert": alert})
        else:  # RESTORED
            if alert and alert.get("status") == "ACTIVE":
                await self._set_status(alert, "CLEARED")

    async def _create(self, key: Tuple[str, str, Optional[str]], fields: Dict[str, Any]) -> Dict[str, Any]:
        """Crea la alerta en PostgreSQL (si hay pool) y la registra en memoria."""
        if self.db and getattr(self.db, "pool", None):
            async with self.db.pool.acquire() as con:
                row = await con.fetchrow(
                    """INSERT INTO alerts (
                        asset_id, sensor_id, category, status, priority, score,
                        failure_mode, s, o, d, criticality, impact_factor, hi,
                        eta_s, eta_variable, diagnosis, affected_assets,
                        parent_alert_id, chattering, recurrent
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6,
                        $7, $8, $9, $10, $11, $12, $13,
                        $14, $15, $16, $17,
                        $18, $19, $20
                    ) RETURNING *""",
                    fields["asset_id"],
                    fields.get("sensor_id"),
                    fields["category"],
                    fields["status"],
                    fields["priority"],
                    float(fields["score"]),
                    fields.get("failure_mode"),
                    fields.get("s"),
                    fields.get("o"),
                    fields.get("d"),
                    int(fields["criticality"]),
                    float(fields.get("impact_factor", 1.0)),
                    fields.get("hi"),
                    fields.get("eta_s"),
                    fields.get("eta_variable"),
                    fields.get("diagnosis"),
                    list(fields.get("affected_assets") or []),
                    fields.get("parent_alert_id"),
                    bool(fields.get("chattering", False)),
                    bool(fields.get("recurrent", False)),
                )
            saved = dict(row)
            saved["deviations"] = fields.get("deviations", {})
            self.open[key] = saved
            await self._log_event(saved["id"], "CREATED", {"priority": saved["priority"], "failure_mode": saved["failure_mode"]})
            log.info("Alerta [%s] #%s creada para %s (%s)", saved["priority"], saved["id"], saved["asset_id"], saved["failure_mode"])
            return saved

        fields["id"] = len(self.open) + 100
        self.open[key] = fields
        log.info("Alerta [%s] creada en memoria para %s (%s)", fields["priority"], fields["asset_id"], fields["failure_mode"])
        return fields

    async def _update(self, alert: Dict[str, Any], fields: Dict[str, Any], changes: Dict[str, Any]) -> None:
        """Actualiza la alerta en memoria y en PostgreSQL."""
        alert.update(fields)
        if self.db and getattr(self.db, "pool", None):
            async with self.db.pool.acquire() as con:
                await con.execute(
                    """UPDATE alerts SET
                        priority = $2, score = $3, failure_mode = $4,
                        s = $5, o = $6, d = $7, impact_factor = $8,
                        hi = $9, eta_s = $10, eta_variable = $11,
                        diagnosis = $12, affected_assets = $13,
                        parent_alert_id = $14, chattering = $15,
                        updated_at = now()
                    WHERE id = $1""",
                    alert["id"],
                    alert["priority"],
                    float(alert["score"]),
                    alert.get("failure_mode"),
                    alert.get("s"),
                    alert.get("o"),
                    alert.get("d"),
                    float(alert.get("impact_factor", 1.0)),
                    alert.get("hi"),
                    alert.get("eta_s"),
                    alert.get("eta_variable"),
                    alert.get("diagnosis"),
                    list(alert.get("affected_assets") or []),
                    alert.get("parent_alert_id"),
                    bool(alert.get("chattering", False)),
                )
            for change_kind, detail in changes.items():
                await self._log_event(alert["id"], change_kind, detail)

    async def _set_status(self, alert: Dict[str, Any], status: str) -> None:
        """Cambia el estado (CLEARED / CLOSED) en memoria y PostgreSQL."""
        alert["status"] = status
        key = (alert["asset_id"], alert["category"], alert.get("sensor_id"))
        self.open.pop(key, None)

        if self.db and getattr(self.db, "pool", None):
            async with self.db.pool.acquire() as con:
                await con.execute(
                    """UPDATE alerts
                       SET status = $2,
                           updated_at = now(),
                           closed_at = CASE WHEN $2 IN ('CLOSED', 'CLEARED') THEN now() ELSE closed_at END
                       WHERE id = $1""",
                    alert["id"],
                    status,
                )
            await self._log_event(alert["id"], "STATUS_CHANGED", {"status": status})

        log.info("Alerta %s pasada a estado %s en %s", alert["id"], status, alert["asset_id"])
        await self.hub.broadcast({"type": "alert", "action": "updated", "alert": alert})

    async def _log_event(self, alert_id: Optional[int], kind: str, detail: Dict[str, Any]) -> None:
        """Guarda la traza de auditoría en alert_events (solo si existe alert_id en BD)."""
        if alert_id is None or not self.db or not getattr(self.db, "pool", None):
            return
        async with self.db.pool.acquire() as con:
            await con.execute(
                "INSERT INTO alert_events (alert_id, kind, detail) VALUES ($1, $2, $3)",
                alert_id,
                kind,
                detail,
            )
    def _is_secondary_candidate(self, failure_mode: Optional[str]) -> bool:
        """Comprueba si el modo FMEA está etiquetado como secondary_candidate en el YAML."""
        if not failure_mode:
            return False
        for mode in self.kb.get("failure_modes", []):
            if mode["code"] == failure_mode:
                return mode.get("secondary_candidate", False)
        return False

    def _update_chattering(self, asset_id: str, t: float, raw_anomalous: bool) -> bool:
        """Detecta chattering (>5 alternancias de raw_anomalous en 60 s)."""
        hist = self.chattering_history[asset_id]
        hist.append((t, raw_anomalous))
        # Filtrar últimos 60 segundos
        cutoff = t - self.twin.tm.get("chattering_window_s", 60)
        recent = [val for ts, val in hist if ts >= cutoff]
        transitions = sum(1 for i in range(1, len(recent)) if recent[i] != recent[i - 1])
        return transitions >= self.twin.tm.get("chattering_max_transitions", 5)

    def _diff(self, old_alert: Dict[str, Any], new_fields: Dict[str, Any]) -> Dict[str, Any]:
        """Detecta cambios de prioridad o diagnóstico para registrar eventos de auditoría."""
        changes = {}
        if old_alert.get("priority") != new_fields.get("priority"):
            changes["PRIORITY_CHANGED"] = {"from": old_alert.get("priority"), "to": new_fields.get("priority")}
        if old_alert.get("failure_mode") != new_fields.get("failure_mode"):
            changes["DIAGNOSIS_CHANGED"] = {"from": old_alert.get("failure_mode"), "to": new_fields.get("failure_mode")}
        return changes


    async def on_quality_event(self, ev: Dict[str, Any]) -> None:
        """Procesa eventos de calidad de datos (SENSOR / COMMUNICATION) — §8.7 (K4)."""
        cat = "COMMUNICATION" if ev.get("code") == "COMM_LOSS" else "SENSOR"
        sensor_id = None if cat == "COMMUNICATION" else ev.get("sensor_id")
        key = (ev["asset_id"], cat, sensor_id)
        alert = self.open.get(key)

        if ev.get("kind") == "FAULT":
            if alert is None:
                kb_mode = next(
                    (m for m in self.kb["failure_modes"] if m["code"] == ev.get("code")),
                    {"S": 4, "O": 4, "D": 3, "action": "Revisar instrumento", "specialty": "INSTR"},
                )
                sensors_list = [ev["sensor_id"]] if cat == "COMMUNICATION" and ev.get("sensor_id") else []
                fields = {
                    "asset_id": ev["asset_id"],
                    "sensor_id": sensor_id,
                    "category": cat,
                    "status": "ACTIVE",
                    "priority": "WARNING" if cat == "COMMUNICATION" else "INFO",
                    "score": float(kb_mode["S"] * kb_mode["O"] * kb_mode["D"]),
                    "failure_mode": ev.get("code"),
                    "s": kb_mode["S"],
                    "o": kb_mode["O"],
                    "d": kb_mode["D"],
                    "criticality": self.twin.assets[ev["asset_id"]]["criticality"],
                    "impact_factor": 1.0,
                    "hi": 1.0,
                    "affected_assets": [],
                    "parent_alert_id": None,
                    "diagnosis": {
                        "identified": True,
                        "failure_mode": ev.get("code"),
                        "name": f"Incidencia de instrumentación: {ev.get('code')}",
                        "confidence": 1.0,
                        "action": kb_mode["action"],
                        "specialty": kb_mode["specialty"],
                        **({"sensors": sensors_list} if cat == "COMMUNICATION" else {}),
                    },
                    "deviations": {},
                }
                alert = await self._create(key, fields)
                await self.hub.broadcast({"type": "alert", "action": "created", "alert": alert})
            elif cat == "COMMUNICATION" and ev.get("sensor_id"):
                sensors_list = alert["diagnosis"].setdefault("sensors", [])
                if ev["sensor_id"] not in sensors_list:
                    sensors_list.append(ev["sensor_id"])
                    await self._update(alert, {"diagnosis": alert["diagnosis"]}, {})
                    await self.hub.broadcast({"type": "alert", "action": "updated", "alert": alert})

        else:  # RESTORED
            if alert and alert.get("status") == "ACTIVE":
                if cat == "COMMUNICATION" and ev.get("sensor_id"):
                    sensors_list = alert["diagnosis"].get("sensors", [])
                    if ev["sensor_id"] in sensors_list:
                        sensors_list.remove(ev["sensor_id"])
                    if sensors_list:
                        await self._update(alert, {"diagnosis": alert["diagnosis"]}, {})
                        await self.hub.broadcast({"type": "alert", "action": "updated", "alert": alert})
                        return
                await self._set_status(alert, "CLEARED")


    async def load_open(self) -> None:
        """Recarga en memoria las alertas abiertas al arrancar el backend."""
        if not self.db or not getattr(self.db, "pool", None):
            return
        async with self.db.pool.acquire() as con:
            rows = await con.fetch("SELECT * FROM alerts WHERE status IN ('ACTIVE', 'IN_PROGRESS')")
        for r in rows:
            d = dict(r)
            key = (d["asset_id"], d["category"], d.get("sensor_id"))
            self.open[key] = d