"""Tests de Alejandro: seed, catálogo/validación de simulación, KPIs, roles y persistencia.

Los tests de BD solo se ejecutan si TEST_DATABASE_URL apunta a un PostgreSQL+TimescaleDB con el
esquema cargado, p. ej.:
  TEST_DATABASE_URL=postgresql://piris:piris@localhost:5432/piris python -m pytest -q
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import current_technician, require_role
from app.seed import build_rows
from app.simulation import ScenarioError, SimulationTracker, build_catalog, validate_injection

ROOT = Path(__file__).resolve().parents[2]
PLANT = yaml.safe_load(open(ROOT / "config/plant_config.yaml", encoding="utf-8"))
KB = yaml.safe_load(open(ROOT / "config/knowledge_base.yaml", encoding="utf-8"))
CATALOG = build_catalog(PLANT, KB)


def run(coro):
    return asyncio.run(coro)


# ---------------- seed ----------------
def test_seed_rows_match_config():
    rows = build_rows(PLANT, KB)
    assert len(rows["assets"]) == 4
    assert len(rows["sensors"]) == 17                       # 5 de la bomba + 4 × 3 CNC
    assert ("P-01", "CNC-02", "coolant_supply") in rows["dependencies"]
    assert len(rows["technicians"]) == 4
    vib = next(s for s in rows["sensors"] if s[0] == "P-01-vibration")
    assert vib[6] is None and vib[7] == 7.1                   # sin alarma baja, alarma alta 7.1
    # los modos *_UNKNOWN no tienen síntomas (distribución uniforme)
    assert not [s for s in rows["symptoms"] if s[0] == "PUMP_UNKNOWN"]
    assert ("PUMP_IMPELLER_WEAR", "flow", "LOW") in rows["symptoms"]


# ---------------- catálogo y validación ----------------
def test_catalog_contains_exactly_the_injectable_scenarios():
    codes = {s["code"] for s in CATALOG}
    assert codes == {"PUMP_IMPELLER_WEAR", "PUMP_BEARING_WEAR", "PUMP_FILTER_CLOGGING", "CNC_TOOL_WEAR",
                     "CNC_SPINDLE_BEARING", "SENSOR_OUT_OF_RANGE", "SENSOR_STUCK", "SENSOR_ERRATIC", "COMM_LOSS"}
    cnc = next(s for s in CATALOG if s["code"] == "CNC_TOOL_WEAR")
    assert cnc["assets"] == ["CNC-01", "CNC-02", "CNC-03"] and cnc["target"] == "asset"
    stuck = next(s for s in CATALOG if s["code"] == "SENSOR_STUCK")
    assert stuck["asset_types"] == ["CNC", "PUMP"] and stuck["target"] == "sensor"


@pytest.mark.parametrize("args, ok", [
    (("PUMP_IMPELLER_WEAR", "P-01", None, 240), True),
    (("COMM_LOSS", "CNC-03", None, 240), True),                  # activo entero
    (("SENSOR_STUCK", "P-01", "P-01-pressure", 240), True),
    (("PUMP_IMPELLER_WEAR", "CNC-01", None, 240), False),        # tipo de activo incorrecto
    (("SENSOR_STUCK", "P-01", None, 240), False),                # falta sensor
    (("SENSOR_STUCK", "P-01", "CNC-01-spindle_vib", 240), False),  # sensor de otro activo
    (("PUMP_IMPELLER_WEAR", "P-01", "P-01-flow", 240), False),   # fallo de activo con sensor
    (("PUMP_IMPELLER_WEAR", "P-01", None, 30), False),           # rampa fuera de rango
    (("PUMP_UNKNOWN", "P-01", None, 240), False),                # no inyectable
    (("NOPE", "P-01", None, 240), False),
    (("PUMP_IMPELLER_WEAR", "X-99", None, 240), False),
])
def test_validate_injection(args, ok):
    if ok:
        validate_injection(CATALOG, PLANT, *args)
    else:
        with pytest.raises(ScenarioError):
            validate_injection(CATALOG, PLANT, *args)


# ---------------- KPIs (§8.10) sin BD ----------------
class FakeHub:
    def __init__(self):
        self.events = []

    async def broadcast(self, ev):
        self.events.append(ev)


class Clock:
    def __init__(self):
        self.t = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += timedelta(seconds=s)


def mech_alert(aid=1, asset="P-01", identified=False, mode=None, parent=None):
    return {"type": "alert", "action": "updated",
            "alert": {"id": aid, "asset_id": asset, "category": "MECHANICAL", "sensor_id": None, "status": "ACTIVE",
                      "parent_alert_id": parent, "failure_mode": mode or "PUMP_UNKNOWN",
                      "diagnosis": {"identified": identified, "failure_mode": mode or "PUMP_UNKNOWN"}}}


def test_kpis_pump_scenario():
    hub, clock = FakeHub(), Clock()
    tr = SimulationTracker(None, hub, CATALOG, clock)
    r = run(tr.on_inject("PUMP_IMPELLER_WEAR", "P-01", None, 240))
    assert r["id"] == 1 and r["detection_latency_s"] is None

    clock.advance(35)                                           # primera alerta: nace «no identificada»
    run(tr.on_event(mech_alert()))
    clock.advance(5)                                            # se concreta el diagnóstico
    run(tr.on_event(mech_alert(identified=True, mode="PUMP_IMPELLER_WEAR")))
    # una alerta secundaria de una CNC no cuenta para la ejecución de la bomba
    run(tr.on_event(mech_alert(aid=2, asset="CNC-01", parent=1)))
    clock.advance(120)
    run(tr.on_evaluation(SimpleNamespace(asset_id="P-01", status="OK", hi=0.0)))

    [v] = run(tr.list_runs())
    assert v["detection_latency_s"] == 35.0
    assert v["diagnosed_mode"] == "PUMP_IMPELLER_WEAR" and v["diagnosis_correct"] is True
    assert v["lead_time_s"] == 125.0
    assert sum(e["type"] == "sim_run" for e in hub.events) == 4     # creación + 3 actualizaciones de KPI


def test_kpis_ignore_preexisting_and_after_repair():
    hub, clock = FakeHub(), Clock()
    tr = SimulationTracker(None, hub, CATALOG, clock)
    run(tr.on_inject("CNC_TOOL_WEAR", "CNC-02", None, 240))
    tr.active[1]["_preexisting"] = {7}                          # alerta que ya estaba abierta al inyectar
    run(tr.on_event(mech_alert(aid=7, asset="CNC-02")))
    assert tr.active[1]["first_alert_at"] is None
    tr.on_repair("CNC-02")
    run(tr.on_event(mech_alert(aid=8, asset="CNC-02")))
    [v] = run(tr.list_runs())
    assert v["first_alert_at"] is None                          # tras reparar ya no se mide


def test_kpis_sensor_scenario_and_wrong_diagnosis():
    hub, clock = FakeHub(), Clock()
    tr = SimulationTracker(None, hub, CATALOG, clock)
    run(tr.on_inject("SENSOR_STUCK", "P-01", "P-01-pressure", 240))
    clock.advance(9)
    other = {"type": "alert", "alert": {"id": 3, "asset_id": "P-01", "category": "SENSOR", "status": "ACTIVE",
                                        "sensor_id": "P-01-flow", "failure_mode": "SENSOR_ERRATIC"}}
    run(tr.on_event(other))                                     # otro sensor: no cuenta
    ok = {"type": "alert", "alert": {**other["alert"], "id": 4, "sensor_id": "P-01-pressure",
                                     "failure_mode": "SENSOR_STUCK"}}
    run(tr.on_event(ok))
    [v] = run(tr.list_runs())
    assert v["detection_latency_s"] == 9.0 and v["diagnosis_correct"] is True and v["lead_time_s"] is None


def test_new_mechanical_injection_ends_previous_run():
    tr = SimulationTracker(None, FakeHub(), CATALOG, Clock())
    run(tr.on_inject("PUMP_IMPELLER_WEAR", "P-01", None, 240))
    run(tr.on_inject("SENSOR_STUCK", "P-01", "P-01-flow", 240))
    run(tr.on_inject("PUMP_BEARING_WEAR", "P-01", None, 240))
    assert sorted(r["scenario"] for r in tr.active.values()) == ["PUMP_BEARING_WEAR", "SENSOR_STUCK"]
    tr.on_reset()
    assert tr.active == {}


# ---------------- roles ----------------
def _role_app():
    app = FastAPI()

    @app.post("/m", dependencies=[require_role("MANAGER")])
    async def m():
        return {"ok": True}

    from fastapi import Depends

    @app.post("/t")
    async def t(tech: str = Depends(current_technician)):
        return {"tech": tech}
    return TestClient(app)


def test_roles():
    c = _role_app()
    assert c.post("/m").status_code == 403
    assert c.post("/m", headers={"X-Role": "OPERATOR"}).status_code == 403
    assert c.post("/m", headers={"X-Role": "manager"}).status_code == 200
    assert c.post("/t", headers={"X-Role": "TECHNICIAN"}).status_code == 403
    assert c.post("/t", headers={"X-Role": "TECHNICIAN", "X-Technician-Id": "T-01"}).json() == {"tech": "T-01"}


# ---------------- BD real (opcional) ----------------
DB_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL no definida")
def test_db_seed_telemetry_and_runs():
    from app.db import Database
    from app.seed import upsert_config

    async def go():
        db = Database(DB_URL)
        await db.connect(retries=1)
        try:
            counts = await upsert_config(db.pool, PLANT, KB)
            await upsert_config(db.pool, PLANT, KB)              # idempotente
            async with db.pool.acquire() as con:
                assert await con.fetchval("SELECT count(*) FROM sensors") == counts["sensors"]
                assert await con.fetchval("SELECT count(*) FROM dependencies") == 3
            now = datetime.now(timezone.utc)
            for i in range(12):
                db.add_telemetry({"ts": (now - timedelta(seconds=i)).isoformat(), "sensor_id": "TEST-x",
                                  "value": float(i)})
            db.add_telemetry({"ts": "basura", "sensor_id": "TEST-x", "value": 1})    # se ignora
            assert await db.flush_telemetry() == 12
            hist = await db.telemetry_history("TEST-x", minutes=1, bucket_s=60)
            assert sum(1 for _ in hist) >= 1 and min(h["min"] for h in hist) == 0.0
            r = await db.insert_run("PUMP_IMPELLER_WEAR", "P-01", None, 240, now)
            r2 = await db.update_run(r["id"], {"first_alert_at": now, "diagnosis_correct": True})
            assert r2["diagnosis_correct"] is True
            async with db.pool.acquire() as con:
                await con.execute("DELETE FROM telemetry WHERE sensor_id = 'TEST-x'")
                await con.execute("DELETE FROM simulation_runs WHERE id = $1", r["id"])
        finally:
            await db.close()
    run(go())
