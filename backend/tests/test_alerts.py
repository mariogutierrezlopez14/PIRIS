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