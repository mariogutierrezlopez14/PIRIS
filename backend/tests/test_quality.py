"""Calidad de dato integrada en el gemelo. Ejecutar desde backend/:  python -m pytest -q

Complementa a test_core.py (reglas sueltas de SensorQuality) comprobando la integración en PlantTwin:
reloj monotónico, exclusión de valores no fiables de la ventana, detección SUSPENDED / OFFLINE y recuperación.
"""
import os

import joblib
import numpy as np
import pytest
import yaml

import app.twin as twin_mod
from app.detection import train_model
from app.quality import SensorQuality
from app.twin import PlantTwin

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
with open(os.path.join(ROOT, "config", "plant_config.yaml"), encoding="utf-8") as fh:
    CFG = yaml.safe_load(fh)
TM = CFG["timing"]
PUMP = {s["variable"]: s for s in CFG["assets"][0]["sensors"]}


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = FakeClock()
    monkeypatch.setattr(twin_mod.time, "monotonic", c)
    return c


@pytest.fixture(scope="module")
def models_dir(tmp_path_factory):
    """Modelos pequeños entrenados con features normales sintéticas (no hace falta data/normal.csv)."""
    d = tmp_path_factory.mktemp("models")
    rng = np.random.default_rng(0)
    for a_type, asset in (("PUMP", CFG["assets"][0]), ("CNC", CFG["assets"][1])):
        variables = [s["variable"] for s in asset["sensors"]]
        means = [s["nominal"] for s in asset["sensors"]]
        stds = [s["noise_sd"] / 5 for s in asset["sensors"]]
        vib_std = [s["noise_sd"] for s in asset["sensors"] if "vib" in s["variable"]]
        X = np.column_stack([rng.normal(m, s, 400) for m, s in zip(means, stds)] +
                            [np.abs(rng.normal(v, v / 10, 400)) for v in vib_std])
        joblib.dump(train_model(X, variables), d / f"{a_type}.joblib")
    return str(d)


@pytest.fixture
def twin(models_dir, clock):
    return PlantTwin(CFG, models_dir)


def msg(sid, value, ts="2026-11-20T10:00:00.000+00:00"):
    return {"sensor_id": sid, "asset_id": sid.rsplit("-", 1)[0], "value": value, "ts": ts}


def feed_normal(twin, clock, seconds, asset="P-01", skip=(), rng=None):
    """Publica `seconds` segundos de valores normales (con ruido) de todos los sensores del activo."""
    rng = rng or np.random.default_rng(1)
    events = []
    for _ in range(seconds):
        clock.t += 1
        for s in CFG["assets"][[a["id"] for a in CFG["assets"]].index(asset)]["sensors"]:
            sid = f"{asset}-{s['variable']}"
            if sid in skip:
                continue
            events += twin.on_measurement(msg(sid, s["nominal"] + rng.normal(0, s["noise_sd"])))
        events += twin.check_timeouts()
    return events


# ---------------- eventos y reloj ----------------
def test_quality_event_contract(twin, clock):
    ev = twin.on_measurement(msg("P-01-flow", -5.0))
    assert ev == [{"sensor_id": "P-01-flow", "asset_id": "P-01", "kind": "FAULT",
                   "code": "SENSOR_OUT_OF_RANGE", "value": -5.0}]


def test_unknown_sensor_is_ignored(twin):
    assert twin.on_measurement(msg("P-01-unknown", 1.0)) == []


def test_timeouts_use_monotonic_clock_not_message_ts(twin, clock):
    # ts de un día antiguo: si se usara el ts del mensaje, el sensor caería OFFLINE al instante
    twin.on_measurement(msg("P-01-flow", 120.0, ts="2020-01-01T00:00:00.000+00:00"))
    assert twin.check_timeouts() == []
    clock.t += TM["sensor_timeout_s"] + 0.1
    ev = twin.check_timeouts()
    assert {"sensor_id": "P-01-flow", "asset_id": "P-01", "kind": "FAULT", "code": "COMM_LOSS", "value": None} in ev


# ---------------- exclusión de la ventana y suspensión ----------------
def test_unreliable_values_do_not_enter_the_window(twin, clock):
    feed_normal(twin, clock, 20)
    clock.t += 1
    twin.on_measurement(msg("P-01-flow", 999.0))               # fuera de rango
    assert 999.0 not in twin.buffers["P-01-flow"]
    assert len(twin.buffers["P-01-flow"]) == 0                  # al detectar el fallo se vacía la ventana
    assert twin.quality["P-01-flow"].status == "SUSPECT"
    # mientras está SUSPECT, ni siquiera los valores buenos entran
    clock.t += 1
    twin.on_measurement(msg("P-01-flow", 120.0))
    assert len(twin.buffers["P-01-flow"]) == 0


def test_erratic_values_before_detection_leave_the_window(twin, clock):
    """Los saltos que llegan antes de marcar ERRATIC no deben quedarse en la ventana tras la recuperación."""
    feed_normal(twin, clock, 20)
    events = []
    for v in (160.0, 120.0, 160.0):                             # 3 saltos > max_step: el 3.º confirma ERRATIC
        clock.t += 1
        events += twin.on_measurement(msg("P-01-flow", v))
    assert any(e["code"] == "SENSOR_ERRATIC" for e in events)
    assert 160.0 not in twin.buffers["P-01-flow"]


def test_asset_evaluation_is_suspended_while_a_sensor_is_not_ok(twin, clock):
    feed_normal(twin, clock, 30)
    assert twin.evaluate("P-01").status == "OK"
    clock.t += 1
    twin.on_measurement(msg("P-01-pressure", 99.0))
    ev = twin.evaluate("P-01")
    assert ev.status == "SUSPENDED" and not ev.confirmed and ev.anomaly_score is None
    assert ev.state == "HEALTHY"                                # se mantiene el estado anterior


def test_stuck_sensor_suspends_detection_without_mechanical_anomaly(twin, clock):
    feed_normal(twin, clock, 30)
    events = []
    for _ in range(15):                                         # presión congelada; resto normal
        clock.t += 1
        events += twin.on_measurement(msg("P-01-pressure", 4.0))
    assert {"kind": "FAULT", "code": "SENSOR_STUCK"}.items() <= events[0].items()
    ev = twin.evaluate("P-01")
    assert ev.status == "SUSPENDED" and ev.state == "HEALTHY" and not ev.confirmed


def test_suspect_sensor_recovers_after_30s_and_window_resumes(twin, clock):
    feed_normal(twin, clock, 30)
    clock.t += 1
    twin.on_measurement(msg("P-01-flow", -1.0))
    events = feed_normal(twin, clock, 31)
    assert any(e["kind"] == "RESTORED" and e["code"] == "SENSOR_OUT_OF_RANGE" for e in events)
    assert twin.quality["P-01-flow"].status == "OK"
    # la ventana se vació al detectar el fallo: se espera a tener media ventana de datos nuevos
    assert twin.evaluate("P-01").status == "SUSPENDED"
    feed_normal(twin, clock, TM["window_s"] // 2)
    assert twin.evaluate("P-01").status == "OK"
    assert all(0 <= v <= 300 for v in twin.buffers["P-01-flow"])


# ---------------- comunicación ----------------
def test_whole_asset_comm_loss_goes_offline_and_back(twin, clock):
    feed_normal(twin, clock, 30, asset="CNC-03")
    twin.evaluate("CNC-03")
    clock.t += TM["sensor_timeout_s"] + 1
    events = twin.check_timeouts()
    cnc3 = [e for e in events if e["asset_id"] == "CNC-03"]
    assert len(cnc3) == 4 and all(e["code"] == "COMM_LOSS" and e["kind"] == "FAULT" for e in cnc3)
    ev = twin.evaluate("CNC-03")
    assert ev.status == "OFFLINE" and ev.state == "OFFLINE" and twin.state["CNC-03"] == "OFFLINE"
    # vuelve con el primer mensaje de cada sensor
    restored = feed_normal(twin, clock, 1, asset="CNC-03")
    assert sum(1 for e in restored if e["kind"] == "RESTORED" and e["code"] == "COMM_LOSS") == 4
    twin.detectors["CNC-03"].consec_anom = 2                    # estado previo: debe reiniciarse al salir de OFFLINE
    twin.evaluate("CNC-03")
    assert twin.detectors["CNC-03"].consec_anom == 0
    assert twin.state["CNC-03"] != "OFFLINE"


def test_single_sensor_comm_loss_suspends_but_is_not_offline(twin, clock):
    feed_normal(twin, clock, 30)
    events = feed_normal(twin, clock, TM["sensor_timeout_s"] + 2, skip={"P-01-current"})
    assert [e["sensor_id"] for e in events if e["code"] == "COMM_LOSS"] == ["P-01-current"]
    ev = twin.evaluate("P-01")
    assert ev.status == "SUSPENDED" and ev.state != "OFFLINE"


def test_maintenance_overrides_state_even_when_suspended(twin, clock):
    feed_normal(twin, clock, 30)
    twin.in_maintenance.add("P-01")
    clock.t += 1
    twin.on_measurement(msg("P-01-flow", -1.0))
    assert twin.evaluate("P-01").state == "MAINTENANCE"


# ---------------- reglas de SensorQuality no cubiertas en test_core ----------------
def test_erratic_jumps_expire_after_30s():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    for t, v in [(0, 120), (1, 160), (2, 120)]:                 # 2 saltos
        q.on_value(t, v)
    assert q.on_value(40, 160) == [] and q.status == "OK"       # el 3.º llega fuera de la ventana de 30 s


def test_out_of_range_does_not_create_a_spurious_jump():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    q.on_value(0, 120)
    q.on_value(1, 999)                                         # fuera de rango: no actualiza last_value
    q.on_value(2, 121)
    assert len(q.jumps) == 0


def test_fault_code_change_emits_a_new_fault():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    assert q.on_value(0, -1) == [("FAULT", "SENSOR_OUT_OF_RANGE")]
    assert q.on_value(1, -1) == []                             # mismo código: no se repite
    events = [e for t in range(2, 12) for e in q.on_value(t, 120.0)]
    assert events == [("FAULT", "SENSOR_STUCK")] and q.fault_code == "SENSOR_STUCK"


def test_offline_restore_then_new_fault_in_same_message():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    q.on_value(0, 120)
    q.check_timeout(10, 5)
    assert q.on_value(11, -3) == [("RESTORED", "COMM_LOSS"), ("FAULT", "SENSOR_OUT_OF_RANGE")]
