"""Tests unitarios del Gestor de Alertas (K3 / K4)."""
import os
from types import SimpleNamespace
import pytest
import yaml

from app.alerts import AlertManager
from app.scoring import build_graph

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
CFG = yaml.safe_load(open(os.path.join(ROOT, "config/plant_config.yaml"), encoding="utf-8"))
KB = yaml.safe_load(open(os.path.join(ROOT, "config/knowledge_base.yaml"), encoding="utf-8"))


class DummyHub:
    def __init__(self):
        self.messages = []

    async def broadcast(self, msg):
        self.messages.append(msg)


class DummyTwin:
    def __init__(self):
        self.cfg = CFG
        self.tm = CFG["timing"]
        self.assets = {a["id"]: a for a in CFG["assets"]}
        self.variables = {
            "P-01": [s["variable"] for s in CFG["assets"][0]["sensors"]],
            "CNC-01": [s["variable"] for s in CFG["assets"][1]["sensors"]],
        }
        self.in_maintenance = set()


@pytest.fixture
def manager():
    hub = DummyHub()
    twin = DummyTwin()
    graph = build_graph(CFG)
    return AlertManager(db=None, hub=hub, twin=twin, kb=KB, graph=graph)


def _make_eval(asset_id, confirmed=True, hi=0.8, deviations=None, t=10.0):
    return SimpleNamespace(
        status="OK",
        asset_id=asset_id,
        confirmed=confirmed,
        raw_anomalous=confirmed,
        hi=hi,
        eta_s=None,
        eta_variable=None,
        deviations=deviations or {},
        t=t,
    )


@pytest.mark.asyncio
async def test_deduplication_and_auto_clear(manager):
    """Deduplicación ISA-18.2: dos evaluaciones seguidas generan 1 sola alerta y despejan al normalizarse."""
    devs = {
        "flow": {"symptom": "LOW"},
        "pressure": {"symptom": "LOW"},
        "vibration": {"symptom": "HIGH"},
        "bearing_temp": {"symptom": "NORMAL"},
        "current": {"symptom": "NORMAL"},
    }
    await manager.on_evaluation(_make_eval("P-01", confirmed=True, deviations=devs, t=10))
    assert len(manager.open) == 1
    alert_id = manager.open[("P-01", "MECHANICAL", None)]["id"]

    await manager.on_evaluation(_make_eval("P-01", confirmed=True, hi=0.6, deviations=devs, t=15))
    assert len(manager.open) == 1
    assert manager.open[("P-01", "MECHANICAL", None)]["id"] == alert_id
    assert manager.open[("P-01", "MECHANICAL", None)]["hi"] == 0.6

    await manager.on_evaluation(_make_eval("P-01", confirmed=False, t=50))
    assert len(manager.open) == 0


@pytest.mark.asyncio
async def test_cascade_secondary_alert_inhibition(manager):
    """Cascada: fallo en P-01 anida CNC_INSUFFICIENT_COOLING en CNC-01 como alerta secundaria."""
    pump_devs = {
        "flow": {"symptom": "LOW"},
        "pressure": {"symptom": "LOW"},
        "vibration": {"symptom": "HIGH"},
        "bearing_temp": {"symptom": "NORMAL"},
        "current": {"symptom": "NORMAL"},
    }
    await manager.on_evaluation(_make_eval("P-01", confirmed=True, deviations=pump_devs, t=10))
    primary_id = manager.open[("P-01", "MECHANICAL", None)]["id"]

    cnc_devs = {
        "coolant_temp": {"symptom": "HIGH"},
        "spindle_temp": {"symptom": "HIGH"},
        "spindle_vib": {"symptom": "NORMAL"},
        "spindle_current": {"symptom": "NORMAL"},
    }
    await manager.on_evaluation(_make_eval("CNC-01", confirmed=True, deviations=cnc_devs, t=20))
    sec_alert = manager.open[("CNC-01", "MECHANICAL", None)]
    assert sec_alert["parent_alert_id"] == primary_id


@pytest.mark.asyncio
async def test_state_based_alarming_in_maintenance(manager):
    """State-Based Alarming: activo en mantenimiento no genera alertas nuevas."""
    manager.twin.in_maintenance.add("CNC-02")
    await manager.on_evaluation(_make_eval("CNC-02", confirmed=True, t=10))
    assert ("CNC-02", "MECHANICAL", None) not in manager.open


@pytest.mark.asyncio
async def test_comm_loss_grouping_by_asset(manager):
    """K4: 4 sensores con COMM_LOSS en CNC-03 generan 1 sola alerta y no se cierra hasta volver los 4."""
    sensors = ["CNC-03-coolant_temp", "CNC-03-spindle_temp", "CNC-03-spindle_vib", "CNC-03-spindle_current"]
    for s in sensors:
        await manager.on_quality_event({"asset_id": "CNC-03", "sensor_id": s, "kind": "FAULT", "code": "COMM_LOSS"})

    assert len(manager.open) == 1
    comm_alert = manager.open[("CNC-03", "COMMUNICATION", None)]
    assert comm_alert["diagnosis"]["sensors"] == sensors

    for s in sensors[:3]:
        await manager.on_quality_event({"asset_id": "CNC-03", "sensor_id": s, "kind": "RESTORED", "code": "COMM_LOSS"})
    assert ("CNC-03", "COMMUNICATION", None) in manager.open
    assert comm_alert["diagnosis"]["sensors"] == ["CNC-03-spindle_current"]

    await manager.on_quality_event({"asset_id": "CNC-03", "sensor_id": sensors[3], "kind": "RESTORED", "code": "COMM_LOSS"})
    assert ("CNC-03", "COMMUNICATION", None) not in manager.open

# ---------------- Rutas REST de Alertas (K5) ----------------
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api import alerts as alerts_api


class _FakeConn:
    def __init__(self, alerts_rows, events_rows=None):
        self._alerts = alerts_rows
        self._events = events_rows or []

    async def fetch(self, query, *args):
        if "FROM alert_events" in query:
            return [e for e in self._events if e["alert_id"] == args[0]]
        if "parent_alert_id = $1" in query:
            return [a for a in self._alerts if a.get("parent_alert_id") == args[0]]
        rows = list(self._alerts)
        if "status IN ('ACTIVE', 'IN_PROGRESS')" in query:
            rows = [a for a in rows if a["status"] in ("ACTIVE", "IN_PROGRESS")]
        if "parent_alert_id IS NULL" in query:
            rows = [a for a in rows if a.get("parent_alert_id") is None]
        return sorted(rows, key=lambda x: x["score"], reverse=True)

    async def fetchrow(self, query, *args):
        return next((a for a in self._alerts if a["id"] == args[0]), None)


class _FakeAcquire:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *exc):
        return False


class _FakeDB:
    def __init__(self, alerts_rows, events_rows=None):
        self.pool = SimpleNamespace(acquire=lambda: _FakeAcquire(_FakeConn(alerts_rows, events_rows)))


def _make_test_client(alerts_rows=None, events_rows=None):
    test_app = FastAPI()
    test_app.include_router(alerts_api.router)
    test_app.state.kb = KB
    test_app.state.db = _FakeDB(alerts_rows or [], events_rows or [])
    return TestClient(test_app)


def test_rest_list_alerts_filters_and_sorting():
    rows = [
        {"id": 1, "asset_id": "P-01", "status": "ACTIVE", "score": 210.0, "parent_alert_id": None},
        {"id": 2, "asset_id": "CNC-01", "status": "ACTIVE", "score": 66.0, "parent_alert_id": 1},
        {"id": 3, "asset_id": "CNC-02", "status": "CLOSED", "score": 120.0, "parent_alert_id": None},
    ]
    client = _make_test_client(rows)

    # Por defecto status=open & include_secondary=true -> id 1 y id 2 ordenados por score desc
    res = client.get("/api/v1/alerts")
    assert res.status_code == 200
    assert [a["id"] for a in res.json()] == [1, 2]

    # include_secondary=false -> filtra la hija (id 2)
    res_no_sec = client.get("/api/v1/alerts?include_secondary=false")
    assert [a["id"] for a in res_no_sec.json()] == [1]

    # status=all -> incluye la cerrada (id 3)
    res_all = client.get("/api/v1/alerts?status=all")
    assert [a["id"] for a in res_all.json()] == [1, 3, 2]


def test_rest_alert_detail_and_404():
    rows = [
        {"id": 10, "asset_id": "P-01", "status": "ACTIVE", "score": 200.0, "parent_alert_id": None},
        {"id": 11, "asset_id": "CNC-01", "status": "ACTIVE", "score": 65.0, "parent_alert_id": 10},
    ]
    events = [{"id": 1, "alert_id": 10, "ts": "2026-01-01T00:00:00Z", "kind": "CREATED", "detail": {}}]
    client = _make_test_client(rows, events)

    res = client.get("/api/v1/alerts/10")
    assert res.status_code == 200
    body = res.json()
    assert body["id"] == 10
    assert len(body["events"]) == 1
    assert [c["id"] for c in body["children"]] == [11]

    res_404 = client.get("/api/v1/alerts/999")
    assert res_404.status_code == 404


def test_rest_list_technicians():
    client = _make_test_client()
    res = client.get("/api/v1/technicians")
    assert res.status_code == 200
    techs = res.json()
    assert len(techs) == 4
    assert techs[0]["id"] == "T-01"
    assert techs[0]["specialty_name"] == "Mecánico"