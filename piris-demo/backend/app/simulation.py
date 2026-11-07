"""Simulación (FR 6.1 / 6.2, §8.10): catálogo de escenarios, validación de inyecciones y KPIs.

Catálogo: se deriva de knowledge_base.yaml (no se duplica la lista del simulador):
  - MECHANICAL inyectables = modos mecánicos que no son *_UNKNOWN ni `secondary_candidate`
    (esos dos solo aparecen como consecuencia de otro fallo, no se pueden provocar directamente).
  - SENSOR_* (requieren sensor) y COMM_LOSS (sensor concreto o activo entero).

KPIs por ejecución (tabla simulation_runs):
  - first_alert_at   1.ª alerta NUEVA del activo tras la inyección, de la categoría que corresponde
                     (mecánica primaria / de ese sensor / de comunicación).
  - diagnosed_mode   último diagnóstico identificado de esa alerta; diagnosis_correct = (== escenario).
  - alarm_limit_at   1.ª evaluación con HI = 0 (se alcanzó un límite de alarma). Solo mecánicos.
  Latencia de detección = first_alert_at - injected_at · Antelación = alarm_limit_at - first_alert_at.

El tracker no depende del código de alertas: escucha los eventos `alert` que se difunden por el
WebSocket (contrato §6.3), así que funciona en cuanto alerts.py los emita.
"""
from __future__ import annotations

import itertools
import logging
from datetime import datetime, timezone

log = logging.getLogger("piris.sim")

# Límites de la rampa de degradación (formulario de simulación, §9.1)
RAMP_S = {"default": 240, "min": 60, "max": 600}


class ScenarioError(ValueError):
    """Parámetros de inyección no válidos (UC-6.1 A1 -> 400)."""


def build_catalog(plant: dict, kb: dict) -> list[dict]:
    assets_by_type: dict[str, list[str]] = {}
    for a in plant["assets"]:
        assets_by_type.setdefault(a["type"], []).append(a["id"])
    all_types = sorted(assets_by_type)
    catalog = []
    for m in kb["failure_modes"]:
        code, cat = m["code"], m["category"]
        if cat == "MECHANICAL":
            if code.endswith("_UNKNOWN") or m.get("secondary_candidate"):
                continue
            target = "asset"
        elif cat == "SENSOR":
            target = "sensor"
        else:                                   # COMMUNICATION
            target = "asset_or_sensor"
        types = all_types if m["asset_type"] == "ANY" else [m["asset_type"]]
        catalog.append({"code": code, "name": m["name"], "category": cat, "target": target,
                        "asset_types": types,
                        "assets": [aid for t in types for aid in assets_by_type.get(t, [])]})
    return catalog


def validate_injection(catalog: list[dict], plant: dict, scenario: str, asset_id: str,
                       sensor_id: str | None, ramp_s: float) -> dict:
    sc = next((s for s in catalog if s["code"] == scenario), None)
    if sc is None:
        raise ScenarioError(f"Escenario desconocido: {scenario}")
    asset = next((a for a in plant["assets"] if a["id"] == asset_id), None)
    if asset is None:
        raise ScenarioError(f"Activo desconocido: {asset_id}")
    if asset["type"] not in sc["asset_types"]:
        raise ScenarioError(f"{scenario} no aplica a {asset_id} (tipo {asset['type']})")
    sensors = {f"{asset_id}-{s['variable']}" for s in asset["sensors"]}
    if sc["target"] == "asset" and sensor_id:
        raise ScenarioError(f"{scenario} es un fallo de activo: no admite sensor_id")
    if sc["target"] == "sensor" and not sensor_id:
        raise ScenarioError(f"{scenario} requiere sensor_id")
    if sensor_id and sensor_id not in sensors:
        raise ScenarioError(f"El sensor {sensor_id} no pertenece a {asset_id}")
    if not RAMP_S["min"] <= ramp_s <= RAMP_S["max"]:
        raise ScenarioError(f"ramp_s debe estar entre {RAMP_S['min']} y {RAMP_S['max']} s")
    return sc


def _seconds(a: datetime | None, b: datetime | None) -> float | None:
    return None if a is None or b is None else round((b - a).total_seconds(), 1)


def run_view(run: dict) -> dict:
    """Fila de simulation_runs + KPIs calculados (lo que consume el panel de simulación)."""
    out = {k: v for k, v in run.items() if not k.startswith("_")}
    out["detection_latency_s"] = _seconds(run.get("injected_at"), run.get("first_alert_at"))
    out["lead_time_s"] = _seconds(run.get("first_alert_at"), run.get("alarm_limit_at"))
    return out


class SimulationTracker:
    def __init__(self, db, hub, catalog: list[dict], clock=lambda: datetime.now(timezone.utc)):
        self.db, self.hub, self.clock = db, hub, clock
        self.category = {s["code"]: s["category"] for s in catalog}
        self.active: dict[int, dict] = {}          # run_id -> run (solo las que siguen en curso)
        self._mem_runs: list[dict] = []            # historial si no hay BD
        self._ids = itertools.count(1)

    # ---------- comandos ----------
    async def on_inject(self, scenario: str, asset_id: str, sensor_id: str | None, ramp_s: float) -> dict:
        now = self.clock()
        if self.category[scenario] == "MECHANICAL":
            # el simulador sustituye el fallo mecánico anterior del activo: esa ejecución deja de medirse
            self._end(lambda r: r["asset_id"] == asset_id and r["_category"] == "MECHANICAL")
        if self.db is not None:
            run = await self.db.insert_run(scenario, asset_id, sensor_id, ramp_s, now)
            preexisting = {a["id"] for a in await self.db.open_alerts(asset_id)}
        else:
            run = {"id": next(self._ids), "scenario": scenario, "asset_id": asset_id, "sensor_id": sensor_id,
                   "ramp_s": ramp_s, "injected_at": now, "first_alert_at": None, "diagnosed_mode": None,
                   "diagnosis_correct": None, "alarm_limit_at": None}
            self._mem_runs.append(run)
            preexisting = set()
        run["_category"], run["_preexisting"] = self.category[scenario], preexisting
        self.active[run["id"]] = run
        await self._publish(run)
        return run_view(run)

    def on_repair(self, asset_id: str):
        self._end(lambda r: r["asset_id"] == asset_id)

    def on_reset(self):
        self._end(lambda r: True)

    def _end(self, pred):
        for rid in [rid for rid, r in self.active.items() if pred(r)]:
            del self.active[rid]

    # ---------- observación ----------
    async def on_evaluation(self, ev):
        """Cada 5 s por activo: HI = 0 -> se alcanzó el límite de alarma."""
        if ev.status != "OK" or ev.hi > 0:
            return
        for run in list(self.active.values()):
            if run["asset_id"] == ev.asset_id and run["_category"] == "MECHANICAL" and run["alarm_limit_at"] is None:
                await self._update(run, {"alarm_limit_at": self.clock()})

    async def on_event(self, event: dict):
        """Listener del WSHub: reacciona a los eventos `alert` (creación o actualización)."""
        if event.get("type") != "alert" or not isinstance(event.get("alert"), dict):
            return
        alert = event["alert"]
        for run in list(self.active.values()):
            if not self._matches(run, alert):
                continue
            changes = {}
            if run["first_alert_at"] is None:
                changes["first_alert_at"] = self.clock()
            mode = self._diagnosed_mode(run, alert)
            if mode is not None and mode != run["diagnosed_mode"]:
                changes |= {"diagnosed_mode": mode, "diagnosis_correct": mode == run["scenario"]}
            if changes:
                await self._update(run, changes)

    @staticmethod
    def _matches(run: dict, alert: dict) -> bool:
        if alert.get("asset_id") != run["asset_id"] or alert.get("id") in run["_preexisting"]:
            return False
        if alert.get("status") not in ("ACTIVE", "IN_PROGRESS", None):
            return False
        cat = run["_category"]
        if cat == "MECHANICAL":
            return alert.get("category") == "MECHANICAL" and alert.get("parent_alert_id") is None
        if cat == "SENSOR":
            return alert.get("category") == "SENSOR" and alert.get("sensor_id") == run["sensor_id"]
        return alert.get("category") == "COMMUNICATION"

    @staticmethod
    def _diagnosed_mode(run: dict, alert: dict) -> str | None:
        if run["_category"] == "MECHANICAL":
            dg = alert.get("diagnosis") or {}
            return dg.get("failure_mode") if dg.get("identified") else None
        return alert.get("failure_mode")          # SENSOR_* / COMM_LOSS: el código detectado

    # ---------- persistencia + difusión ----------
    async def _update(self, run: dict, fields: dict):
        if self.db is not None:
            row = await self.db.update_run(run["id"], fields)
            run.update({k: row[k] for k in fields})
        else:
            run.update(fields)
        log.info("KPI run %s: %s", run["id"], fields)
        await self._publish(run)

    async def _publish(self, run: dict):
        await self.hub.broadcast({"type": "sim_run", "run": run_view(run)})

    async def list_runs(self, limit: int = 50) -> list[dict]:
        rows = await self.db.list_runs(limit) if self.db is not None else list(reversed(self._mem_runs))[:limit]
        return [run_view(r) for r in rows]
