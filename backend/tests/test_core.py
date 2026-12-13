"""Tests unitarios del núcleo. Ejecutar desde backend/:  PLANT_CONFIG=../config/plant_config.yaml python -m pytest -q"""
import os

import numpy as np
import pytest
import yaml

from app.detection import AssetDetector, AssetTypeModel, deviation, symptom, train_t2q
from app.diagnosis import Diagnoser
from app.quality import SensorQuality
from app.scoring import build_graph, downstream, priority

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
CFG = yaml.safe_load(open(os.path.join(ROOT, "config/plant_config.yaml"), encoding="utf-8"))
KB = yaml.safe_load(open(os.path.join(ROOT, "config/knowledge_base.yaml"), encoding="utf-8"))
TM = CFG["timing"]
PUMP = {s["variable"]: s for s in CFG["assets"][0]["sensors"]}
CNC = {s["variable"]: s for s in CFG["assets"][1]["sensors"]}


# ---------------- calidad de dato ----------------
def test_out_of_range_is_immediate():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    assert q.on_value(0, -5.0) == [("FAULT", "SENSOR_OUT_OF_RANGE")]
    assert q.status == "SUSPECT"


def test_stuck_after_10_identical_values():
    q = SensorQuality("P-01-pressure", PUMP["pressure"])
    events = [e for t in range(10) for e in q.on_value(t, 4.0)]
    assert events == [("FAULT", "SENSOR_STUCK")]


def test_erratic_after_3_jumps_in_30s():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    values = [120, 160, 120, 160]                # 3 saltos de 40 > max_step 15
    events = [e for t, v in enumerate(values) for e in q.on_value(t, v)]
    assert ("FAULT", "SENSOR_ERRATIC") in events


def test_timeout_and_restore():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    q.on_value(0, 120.0)
    assert q.check_timeout(5.0, 5) == []          # justo en el límite: aún OK
    assert q.check_timeout(5.1, 5) == [("FAULT", "COMM_LOSS")]
    assert q.on_value(6, 120.5) == [("RESTORED", "COMM_LOSS")]


def test_suspect_recovers_after_30s_without_incidents():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    q.on_value(0, -1.0)
    rng = np.random.default_rng(0)
    events = [e for t in range(1, 32) for e in q.on_value(t, 120 + rng.normal(0, 1.5))]
    assert ("RESTORED", "SENSOR_OUT_OF_RANGE") in events and q.status == "OK"


# ---------------- desviación, síntomas, HI ----------------
def test_deviation_sign_and_limits():
    assert deviation(120, PUMP["flow"]) == 0
    assert deviation(80, PUMP["flow"]) == pytest.approx(-1.0)      # límite bajo
    assert deviation(150, PUMP["flow"]) == pytest.approx(1.0)      # límite alto
    assert deviation(1.0, PUMP["vibration"]) == 0                  # sin límite bajo -> 0
    assert symptom(0.12, 0.10) == "HIGH" and symptom(-0.12, 0.10) == "LOW" and symptom(0.05, 0.10) == "NORMAL"


class _FakeModel(AssetTypeModel):
    """Modelo falso: anómalo si la media del primer feature se aleja del nominal."""
    def __init__(self, variables, nominal):
        super().__init__(variables, None, 0.5)
        self.nominal = nominal

    def score(self, x):
        return 1.0 if abs(x[0] - self.nominal) > 1 else 0.0


def _window(flow):
    return {v: np.full(30, flow if v == "flow" else PUMP[v]["nominal"]) for v in PUMP}


def test_persistence_and_clear():
    det = AssetDetector("P-01", PUMP, _FakeModel(list(PUMP), 120), TM)
    states = [det.evaluate(t * 5, _window(110), False).confirmed for t in range(3)]
    assert states == [False, False, True]          # 3 evaluaciones seguidas -> confirmada
    cleared = [det.evaluate(100 + t * 5, _window(120), False).confirmed for t in range(6)]
    assert cleared[-1] is False and cleared[-2] is True   # 6 normales -> despejada


def test_eta_linear_trend():
    det = AssetDetector("P-01", PUMP, _FakeModel(list(PUMP), 120), TM)
    ev = None
    for k in range(18):                             # caudal baja 0.4 l/min/s -> |d| sube 0.01/s
        t = k * 5
        ev = det.evaluate(t, _window(118 - 0.4 * t), False)
    # |d| actual = (2 + 0.4*85)/40 = 0.9 ; pendiente 0.01/s -> ETA = 10 s
    assert ev.eta_variable == "flow" and ev.eta_s == pytest.approx(10, abs=0.5)
    assert ev.state == "CRITICAL"


# ---------------- modelo T²+Q (PCA) ----------------
def _pump_noise(rng, n, flow=120.0):
    """n segundos de la bomba con el ruido de la configuración (filas = segundos)."""
    return np.column_stack([rng.normal(flow if v == "flow" else PUMP[v]["nominal"], PUMP[v]["noise_sd"], n)
                            for v in PUMP])


def _as_window(X):
    return {v: X[:, k] for k, v in enumerate(PUMP)}


def test_t2q_quiet_on_normal_noise_and_fires_on_mean_shift():
    rng = np.random.default_rng(0)
    m = train_t2q(_pump_noise(rng, 3600), list(PUMP))
    assert m.pca.n_components_ < len(PUMP) and m.q_lim > 0       # siempre queda un residuo para Q
    normal = [m.score_window(_as_window(_pump_noise(rng, 30))) for _ in range(200)]
    assert max(normal) < m.threshold                          # 200 ventanas normales nuevas: ninguna anómala
    shifted = m.score_window(_as_window(_pump_noise(rng, 30, flow=126.0)))   # caudal +4 σ
    assert shifted > m.threshold


def test_t2q_accepts_series_of_different_length():
    """Si se pierde un mensaje, una serie de la ventana tiene un valor menos."""
    rng = np.random.default_rng(1)
    m = train_t2q(_pump_noise(rng, 600), list(PUMP))
    w = _as_window(_pump_noise(rng, 30))
    w["flow"] = w["flow"][1:]
    assert 0 <= m.score_window(w) < m.threshold


def test_detector_works_with_t2q_model():
    rng = np.random.default_rng(2)
    det = AssetDetector("P-01", PUMP, train_t2q(_pump_noise(rng, 3600), list(PUMP)), TM)
    states = [det.evaluate(t * 5, _as_window(_pump_noise(rng, 30, flow=105.0)), False).confirmed for t in range(3)]
    assert states == [False, False, True]


# ---------------- diagnóstico ----------------
@pytest.mark.parametrize("asset_type,variables", [("PUMP", list(PUMP)), ("CNC", list(CNC))])
def test_each_mode_pattern_is_identified(asset_type, variables):
    dg = Diagnoser(asset_type, variables, KB)
    for mode in dg.modes:
        if mode["code"].endswith("_UNKNOWN"):
            continue
        res = dg.diagnose(mode["symptoms"])
        assert res["failure_mode"] == mode["code"], (mode["code"], res["candidates"])
        assert res["confidence"] >= KB["symptom_model"]["min_confidence"]


def test_all_normal_is_not_identified():
    dg = Diagnoser("PUMP", list(PUMP), KB)
    res = dg.diagnose({v: "NORMAL" for v in PUMP})
    assert res["identified"] is False and res["failure_mode"] == "PUMP_UNKNOWN"


# ---------------- priorización ----------------
def test_priority_examples():
    g = build_graph(CFG)
    assert downstream(g, "P-01") == ["CNC-01", "CNC-02", "CNC-03"]
    p = priority(8, 4, 4, "P-01", g, hi=1.0, thresholds=CFG["priority_thresholds"])
    assert p["impact_factor"] == 1.6 and p["score"] == pytest.approx(204.8) and p["priority"] == "CRITICAL"
    p = priority(6, 6, 3, "CNC-03", g, hi=1.0, thresholds=CFG["priority_thresholds"])
    assert p["score"] == pytest.approx(64.8) and p["priority"] == "WARNING"
    p = priority(6, 6, 3, "CNC-01", g, hi=0.5, thresholds=CFG["priority_thresholds"])
    assert p["score"] == pytest.approx(162.0) and p["priority"] == "CRITICAL"

# ---------------- casos límite ----------------
def test_diagnosis_partial_evidence_when_sensor_fails():
    """Caso Límite 1: Sensor caído/inválido. Solo llega evidencia parcial."""
    dg = Diagnoser("PUMP", list(PUMP), KB)
    # Solo enviamos flow y pressure (vibration, bearing_temp y current no están disponibles)
    partial_symptoms = {"flow": "LOW", "pressure": "LOW"}
    res = dg.diagnose(partial_symptoms)
    assert "failure_mode" in res
    assert res["evidence"] == partial_symptoms


def test_scoring_boundary_hi_values():
    """Caso Límite 2: HI = 1.0 (salud perfecta) vs HI = 0.0 (degradación total)."""
    g = build_graph(CFG)
    # HI = 1.0 -> multiplicador (2 - 1.0) = 1.0
    p_healthy = priority(8, 4, 4, "P-01", g, hi=1.0, thresholds=CFG["priority_thresholds"])
    # HI = 0.0 -> multiplicador (2 - 0.0) = 2.0 (el score se duplica)
    p_critical = priority(8, 4, 4, "P-01", g, hi=0.0, thresholds=CFG["priority_thresholds"])
    assert p_critical["score"] == pytest.approx(p_healthy["score"] * 2)


def test_scoring_isolated_asset_no_downstream():
    """Caso Límite 3: Activo final sin dependencias aguas abajo (CNC-03)."""
    g = build_graph(CFG)
    assert downstream(g, "CNC-03") == []
    p = priority(6, 6, 3, "CNC-03", g, hi=1.0, thresholds=CFG["priority_thresholds"])
    assert p["impact_factor"] == 1.0