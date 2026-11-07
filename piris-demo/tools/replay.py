"""Test de aceptación offline: reproduce el pipeline de la demo (sin MQTT ni BD) en tiempo simulado.

Uso (desde la raíz del repo):  python tools/replay.py all
                               python tools/replay.py PUMP_IMPELLER_WEAR CNC_TOOL_WEAR
Entrena con 60 min normales, comprueba falsos positivos en otros 60 min y ejecuta los escenarios.
"""
from __future__ import annotations

import sys
from collections import deque

import numpy as np
import yaml

import os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "backend"), os.path.join(ROOT, "simulator")]

from app.detection import AssetDetector, train_model, window_features   # noqa: E402
from app.diagnosis import Diagnoser                                      # noqa: E402
from app.quality import SensorQuality                                    # noqa: E402
from app.scoring import build_graph, priority, upstream                  # noqa: E402
from sim.model import PlantModel, load_config                            # noqa: E402

CFG = load_config(os.path.join(ROOT, "config/plant_config.yaml"))
KB = yaml.safe_load(open(os.path.join(ROOT, "config/knowledge_base.yaml"), encoding="utf-8"))
TM = CFG["timing"]
G = build_graph(CFG)
ASSETS = {a["id"]: a for a in CFG["assets"]}
VARS = {a["id"]: [s["variable"] for s in a["sensors"]] for a in CFG["assets"]}
TYPES = {"PUMP": VARS["P-01"], "CNC": VARS["CNC-01"]}


def collect_windows(model: PlantModel, seconds: int):
    """Genera datos normales y devuelve features por tipo de activo."""
    buf = {sid: deque(maxlen=TM["window_s"]) for sid in model.sensors}
    X = {"PUMP": [], "CNC": []}
    for k in range(seconds):
        for sid, v in model.step().items():
            buf[sid].append(v)
        if k >= TM["window_s"] and k % TM["eval_period_s"] == 0:
            for aid, a in ASSETS.items():
                w = {var: np.array(buf[f"{aid}-{var}"]) for var in VARS[aid]}
                X[a["type"]].append(window_features(w, VARS[aid]))
    return {t: np.array(x) for t, x in X.items()}


class Pipeline:
    def __init__(self, models, seed):
        self.sim = PlantModel(CFG, seed=seed)
        self.quality = {}
        for sid, (aid, s) in self.sim.sensors.items():
            self.quality[sid] = SensorQuality(sid, s)
        self.buf = {sid: deque(maxlen=TM["window_s"]) for sid in self.sim.sensors}
        self.det = {aid: AssetDetector(aid, {s["variable"]: s for s in a["sensors"]}, models[a["type"]], TM)
                    for aid, a in ASSETS.items()}
        self.diag = {t: Diagnoser(t, v, KB) for t, v in TYPES.items()}
        self.state = {aid: "HEALTHY" for aid in ASSETS}
        self.alerts = {}      # asset_id -> alert dict (solo una alerta mecánica activa por activo)
        self.log = []

    def emit(self, t, msg):
        self.log.append((t, msg))

    def tick(self):
        t = self.sim.t
        for sid, v in self.sim.step().items():
            if v is None:
                continue
            for kind, code in self.quality[sid].on_value(t, v):
                self.emit(t, f"[CALIDAD] {sid}: {kind} {code}")
            if self.quality[sid].status == "OK":
                self.buf[sid].append(v)
        for sid, q in self.quality.items():
            for kind, code in q.check_timeout(t, TM["sensor_timeout_s"]):
                self.emit(t, f"[CALIDAD] {sid}: {kind} {code}")
        if int(t) % TM["eval_period_s"] == 0 and t >= TM["window_s"]:
            for aid in ASSETS:
                self.evaluate(t, aid)

    def evaluate(self, t, aid):
        sids = [f"{aid}-{v}" for v in VARS[aid]]
        statuses = [self.quality[s].status for s in sids]
        if self.state[aid] == "OFFLINE" and not all(s == "OFFLINE" for s in statuses):
            self.det[aid].reset()
        if all(s == "OFFLINE" for s in statuses):
            new_state = "OFFLINE"
            ev = None
        else:
            suspended = any(s != "OK" for s in statuses) or any(len(self.buf[s]) < TM["window_s"] // 2 for s in sids)
            w = {v: np.array(self.buf[f"{aid}-{v}"]) for v in VARS[aid]}
            ev = self.det[aid].evaluate(t, w, suspended)
            new_state = ev.state if ev.status == "OK" else self.state[aid]
        if new_state != self.state[aid]:
            extra = ""
            if ev and ev.status == "OK":
                extra = f" HI={ev.hi:.2f} ETA={None if ev.eta_s is None else round(ev.eta_s)}s ({ev.eta_variable})"
            self.emit(t, f"[ESTADO] {aid}: {self.state[aid]} -> {new_state}{extra}")
            self.state[aid] = new_state
        if ev and ev.status == "OK" and ev.confirmed:
            self.update_alert(t, aid, ev)

    def update_alert(self, t, aid, ev):
        a_type = ASSETS[aid]["type"]
        symptoms = {v: d["symptom"] for v, d in ev.deviations.items()}
        dg = self.diag[a_type].diagnose(symptoms)
        pr = priority(dg["S"], dg["O"], dg["D"], aid, G, ev.hi, CFG["priority_thresholds"])
        parent = None
        if dg["failure_mode"] in ("CNC_INSUFFICIENT_COOLING", "CNC_UNKNOWN"):
            parent = next((u for u in upstream(G, aid) if u in self.alerts), None)
        key = (dg["failure_mode"], pr["priority"], parent)
        old = self.alerts.get(aid)
        if old is None or old["key"] != key:
            cands = ", ".join(f'{c["code"]}={c["probability"]}' for c in dg["candidates"])
            self.emit(t, f"[ALERTA {'NUEVA' if old is None else 'ACTUALIZADA'}] {aid} {pr['priority']} score={pr['score']} "
                         f"RPN={pr['rpn']} impact={pr['impact_factor']} | diag={dg['failure_mode']} "
                         f"(conf {dg['confidence']}) [{cands}] | síntomas={symptoms}"
                         + (f" | SECUNDARIA de {parent}" if parent else "")
                         + (f" | ETA {round(ev.eta_s)}s {ev.eta_variable}" if ev.eta_s is not None else ""))
        self.alerts[aid] = {"key": key}


def run_scenario(models, name, scenario, asset, sensor=None, ramp=240, pre=60, dur=420, seed=7, repair_at=None):
    p = Pipeline(models, seed)
    for _ in range(pre):
        p.tick()
    p.sim.inject(scenario, asset, sensor, ramp)
    p.emit(p.sim.t, f">>> INYECCIÓN {scenario} en {asset}{'/' + sensor if sensor else ''} (rampa {ramp}s)")
    for k in range(dur):
        if repair_at is not None and k == repair_at:
            p.sim.repair(asset)
            p.emit(p.sim.t, f">>> REPARACIÓN {asset}")
        p.tick()
    print(f"\n===== {name} =====")
    for t, msg in p.log:
        print(f"t={int(t - pre):+5d}s  {msg}")


if __name__ == "__main__":
    data = collect_windows(PlantModel(CFG, seed=1), 3600)
    models = {t: train_model(X, TYPES[t]) for t, X in data.items()}
    print({t: (X.shape, round(models[t].threshold, 4)) for t, X in data.items()})

    # Falsos positivos: 60 min de operación normal con otra semilla
    p = Pipeline(models, seed=99)
    for _ in range(3600):
        p.tick()
    print("Falsos positivos en 60 min normales:", [m for _, m in p.log] or "ninguno")

    which = sys.argv[1:] or ["all"]
    S = [
        ("Bomba: desgaste rodete", "PUMP_IMPELLER_WEAR", "P-01", None, 240),
        ("Bomba: rodamiento", "PUMP_BEARING_WEAR", "P-01", None, 240),
        ("Bomba: filtro obstruido", "PUMP_FILTER_CLOGGING", "P-01", None, 240),
        ("CNC-02: desgaste herramienta", "CNC_TOOL_WEAR", "CNC-02", None, 240),
        ("CNC-03: rodamiento husillo", "CNC_SPINDLE_BEARING", "CNC-03", None, 240),
        ("Sensor congelado P-01-pressure", "SENSOR_STUCK", "P-01", "P-01-pressure", 0),
        ("Sensor fuera de rango CNC-01-spindle_temp", "SENSOR_OUT_OF_RANGE", "CNC-01", "CNC-01-spindle_temp", 0),
        ("Sensor errático P-01-flow", "SENSOR_ERRATIC", "P-01", "P-01-flow", 0),
        ("Comunicación CNC-03 caída", "COMM_LOSS", "CNC-03", None, 0),
    ]
    for name, sc, asset, sensor, ramp in S:
        if "all" in which or sc in which:
            run_scenario(models, name, sc, asset, sensor, ramp,
                         dur=300 if ramp == 0 else 420, repair_at=200 if ramp == 0 else None)
