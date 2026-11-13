"""Tests unitarios del Gestor de Órdenes de Trabajo y Verificación 120s (K6)."""
import os
from types import SimpleNamespace
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.alerts import AlertManager
from app.api import workorders as workorders_api
from app.scoring import build_graph
from app.workorders import WorkOrderManager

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
        self.tm = dict(CFG["timing"])
        self.assets = {a["id"]: a for a in CFG["assets"]}
        self.variables = {
            "P-01": [s["variable"] for s in CFG["assets"][0]["sensors"]],
            "CNC-01": [s["variable"] for s in CFG["assets"][1]["sensors"]],
        }
        self.in_maintenance = set()


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeConn:
    def __init__(self, state):
        self.state = state

    def transaction(self):
        return _FakeTx()

    async def fetchrow(self, query, *args):
        if "FROM alerts WHERE id = $1" in query:
            return self.state["alerts"].get(args[0])
        if "FROM work_orders WHERE alert_id = $1" in query:
            return next(
                (w for w in self.state["wos"].values() if w["alert_id"] == args[0] and w["status"] != "CLOSED"),
                None,
            )
        if "INSERT INTO work_orders" in query:
            wo_id = len(self.state["wos"]) + 1
            wo = {
                "id": wo_id,
                "alert_id": args[0],
                "asset_id": args[1],
                "technician_id": args[2],
                "status": "ASSIGNED",
                "instructions": args[3],
                "diagnosis_snapshot": args[4],
                "reopen_count": 0,
                "verification": None,
            }
            self.state["wos"][wo_id] = wo
            return wo
        if "FROM work_orders WHERE id = $1" in query:
            return self.state["wos"].get(args[0])
        if "UPDATE work_orders" in query and "SET status = 'IN_PROGRESS'" in query:
            wo = self.state["wos"][args[0]]
            wo["status"] = "IN_PROGRESS"
            return wo
        if "UPDATE work_orders" in query and "SET status = 'IN_VERIFICATION'" in query:
            wo = self.state["wos"][args[0]]
            wo["status"] = "IN_VERIFICATION"
            wo["actions"] = args[1]
            wo["components"] = args[2]
            wo["observations"] = args[3]
            wo["verification"] = args[4]
            return wo
        if "UPDATE alerts" in query and "SET status = 'ACTIVE', recurrent = TRUE" in query:
            a = self.state["alerts"][args[0]]
            a["status"] = "ACTIVE"
            a["recurrent"] = True
            return a
        return None

    async def fetch(self, query, *args):
        if "FROM work_orders w" in query:
            rows = list(self.state["wos"].values())
            if args:
                rows = [w for w in rows if w["status"] == args[0]]
            return rows
        if "UPDATE alerts" in query and "SET status = 'CLOSED'" in query:
            closed = []
            for a in self.state["alerts"].values():
                if (a["id"] == args[0] or a.get("parent_alert_id") == args[0]) and a["status"] in ("ACTIVE", "IN_PROGRESS"):
                    a["status"] = "CLOSED"
                    closed.append(a)
            return closed
        return []

    async def execute(self, query, *args):
        if "UPDATE alerts SET status = 'IN_PROGRESS'" in query:
            self.state["alerts"][args[0]]["status"] = "IN_PROGRESS"
        elif "UPDATE work_orders" in query and "SET status = 'CLOSED'" in query:
            self.state["wos"][args[0]]["status"] = "CLOSED"
            self.state["wos"][args[0]]["verification"] = args[1]
        elif "UPDATE work_orders" in query and "SET status = 'REOPENED'" in query:
            self.state["wos"][args[0]]["status"] = "REOPENED"
            self.state["wos"][args[0]]["reopen_count"] = args[1]
            self.state["wos"][args[0]]["verification"] = args[2]
        elif "UPDATE work_orders SET verification" in query:
            self.state["wos"][args[0]]["verification"] = args[1]


class _FakeAcquire:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *exc):
        return False


class _FakeDB:
    def __init__(self):
        self.state = {
            "alerts": {
                1: {
                    "id": 1,
                    "asset_id": "P-01",
                    "sensor_id": None,
                    "category": "MECHANICAL",
                    "status": "ACTIVE",
                    "priority": "CRITICAL",
                    "score": 210.0,
                    "parent_alert_id": None,
                    "diagnosis": {"action": "Sustituir rodete de bomba"},
                },
                2: {
                    "id": 2,
                    "asset_id": "CNC-01",
                    "sensor_id": None,
                    "category": "MECHANICAL",
                    "status": "ACTIVE",
                    "priority": "WARNING",
                    "score": 66.0,
                    "parent_alert_id": 1,
                    "diagnosis": {"action": "Revisar refrigeración"},
                },
            },
            "wos": {},
        }
        self.pool = SimpleNamespace(acquire=lambda: _FakeAcquire(_FakeConn(self.state)))


@pytest.fixture
def wo_env():
    hub = DummyHub()
    twin = DummyTwin()
    db = _FakeDB()
    alerts = AlertManager(db=db, hub=hub, twin=twin, kb=KB, graph=build_graph(CFG))
    alerts.open[("P-01", "MECHANICAL", None)] = db.state["alerts"][1]
    alerts.open[("CNC-01", "MECHANICAL", None)] = db.state["alerts"][2]
    mgr = WorkOrderManager(db=db, hub=hub, twin=twin, alerts=alerts, kb=KB)
    return mgr, db, twin, alerts


def _make_eval(asset_id, confirmed=False, hi=0.98):
    return SimpleNamespace(status="OK", asset_id=asset_id, confirmed=confirmed, hi=hi)


@pytest.mark.asyncio
async def test_work_order_lifecycle_and_120s_verification_pass(wo_env):
    """Flujo completo: ASSIGNED -> IN_PROGRESS (mantenimiento) -> IN_VERIFICATION (120s OK) -> CLOSED."""
    mgr, db, twin, alerts = wo_env

    # 1. Crear OT -> alerta pasa a IN_PROGRESS
    wo = await mgr.create(alert_id=1, technician_id="T-01")
    assert wo["status"] == "ASSIGNED"
    assert db.state["alerts"][1]["status"] == "IN_PROGRESS"

    # 2. Iniciar OT -> activo entra en twin.in_maintenance (State-Based Alarming)
    wo = await mgr.start(wo["id"])
    assert wo["status"] == "IN_PROGRESS"
    assert "P-01" in twin.in_maintenance

    # 3. Completar OT -> sale de mantenimiento y entra en ventana de verificación de 120s
    wo = await mgr.complete(wo["id"], actions="Rodete sustituido", components="IMP-01")
    assert wo["status"] == "IN_VERIFICATION"
    assert "P-01" not in twin.in_maintenance
    assert "P-01" in mgr.verifying

    # 4. Simular 24 evaluaciones normales de 5s (24 * 5 = 120s)
    for _ in range(23):
        await mgr.on_evaluation(_make_eval("P-01", confirmed=False))
        assert "P-01" in mgr.verifying

    await mgr.on_evaluation(_make_eval("P-01", confirmed=False))
    assert "P-01" not in mgr.verifying
    assert db.state["wos"][wo["id"]]["status"] == "CLOSED"
    # Tanto la alerta primaria (1) como su secundaria en cascada (2) quedan CLOSED
    assert db.state["alerts"][1]["status"] == "CLOSED"
    assert db.state["alerts"][2]["status"] == "CLOSED"
    assert len(alerts.open) == 0


@pytest.mark.asyncio
async def test_work_order_verification_fail_reopens_alert_as_recurrent(wo_env):
    """Si reaparece anomalía confirmada en la ventana de 120s, la OT se reabre y la alerta es recurrent."""
    mgr, db, _, _ = wo_env

    wo = await mgr.create(alert_id=1, technician_id="T-01")
    await mgr.start(wo["id"])
    await mgr.complete(wo["id"], actions="Ajuste provisional")

    # 2 evaluaciones normales y luego reaparece anomalía confirmada
    await mgr.on_evaluation(_make_eval("P-01", confirmed=False))
    await mgr.on_evaluation(_make_eval("P-01", confirmed=True, hi=0.62))

    assert "P-01" not in mgr.verifying
    assert db.state["wos"][wo["id"]]["status"] == "REOPENED"
    assert db.state["wos"][wo["id"]]["reopen_count"] == 1
    assert db.state["alerts"][1]["status"] == "ACTIVE"
    assert db.state["alerts"][1]["recurrent"] is True


def test_rest_work_orders_endpoints(wo_env):
    """Comprueba los 4 endpoints REST de /api/v1/work-orders."""
    mgr, db, _, _ = wo_env
    test_app = FastAPI()
    test_app.include_router(workorders_api.router)
    test_app.state.db = db
    test_app.state.workorders = mgr
    client = TestClient(test_app)

    # POST /work-orders
    res = client.post("/api/v1/work-orders", json={"alert_id": 1, "technician_id": "T-01"})
    assert res.status_code == 201
    wo_id = res.json()["id"]

    # GET /work-orders?status=ASSIGNED
    res_list = client.get("/api/v1/work-orders?status=ASSIGNED")
    assert res_list.status_code == 200
    assert len(res_list.json()) == 1

    # POST /work-orders/{id}/start
    res_start = client.post(f"/api/v1/work-orders/{wo_id}/start")
    assert res_start.status_code == 200
    assert res_start.json()["status"] == "IN_PROGRESS"

    # POST /work-orders/{id}/complete
    res_comp = client.post(f"/api/v1/work-orders/{wo_id}/complete", json={"actions": "Reparado"})
    assert res_comp.status_code == 200
    assert res_comp.json()["status"] == "IN_VERIFICATION"