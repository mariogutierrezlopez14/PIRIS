"""Test de aceptación offline: reproduce el pipeline de la demo (sin MQTT ni BD) en tiempo simulado.

Uso (desde la raíz del repo):  python tools/replay.py all
                               python tools/replay.py PUMP_IMPELLER_WEAR CNC_TOOL_WEAR
                               python tools/replay.py all -q      (solo el resumen de criterios)
                               python tools/replay.py all -q --model iforest
  --model t2q      PCA T²+Q calibrado en cada activo (por defecto)
  --model iforest  Isolation Forest por tipo de activo (detector anterior, para comparar)
Entrena con 60 min normales, comprueba falsos positivos en otros 60 min, ejecuta los escenarios y al final
comprueba los criterios de aceptación. Si alguno falla sale con código 1 (lo usa tools/ci.py).
"""
from __future__ import annotations

import sys
from collections import deque

import numpy as np
import yaml

import os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "backend"), os.path.join(ROOT, "simulator")]

from app.detection import AssetDetector, train_model, train_t2q, window_features   # noqa: E402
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
# modos que pueden ser consecuencia de un fallo aguas arriba (igual que en alerts.py)
SECONDARY = {m["code"] for m in KB["failure_modes"] if m.get("secondary_candidate")}

SCENARIOS = [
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


def collect_windows(model: PlantModel, seconds: int):
    """Genera datos normales y devuelve features por tipo de activo."""
    buf = {sid: deque(maxlen=TM["window_s"]) for sid in model.sensors}
    X = {"PUMP": [], "CNC": []}
    for k in range(seconds):
        for sid, v in model.step().items():
            if v is not None:                     # perfil realista: mensajes perdidos
                buf[sid].append(v)
        if k >= TM["window_s"] and k % TM["eval_period_s"] == 0:
            for aid, a in ASSETS.items():
                w = {var: np.array(buf[f"{aid}-{var}"]) for var in VARS[aid]}
                X[a["type"]].append(window_features(w, VARS[aid]))
    return {t: np.array(x) for t, x in X.items()}


def collect_series(model: PlantModel, seconds: int):
    """Datos normales a 1 Hz por activo (filas = segundos); un mensaje perdido repite el último valor."""
    last = {sid: s["nominal"] for sid, (_, s) in model.sensors.items()}
    rows = []
    for _ in range(seconds):
        last.update({sid: v for sid, v in model.step().items() if v is not None})
        rows.append(dict(last))
    return {aid: np.array([[r[f"{aid}-{v}"] for v in VARS[aid]] for r in rows]) for aid in ASSETS}


def train_models(kind="t2q"):
    """t2q: un modelo por activo (claves P-01, CNC-01...). iforest: uno por tipo (claves PUMP, CNC)."""
    if kind == "t2q":
        data = collect_series(PlantModel(CFG, seed=1), 3600)
        return {aid: train_t2q(X, VARS[aid], TM["window_s"]) for aid, X in data.items()}
    data = collect_windows(PlantModel(CFG, seed=1), 3600)
    return {t: train_model(X, TYPES[t]) for t, X in data.items()}


class Pipeline:
    def __init__(self, models, seed):
        self.sim = PlantModel(CFG, seed=seed)
        self.quality = {}
        for sid, (aid, s) in self.sim.sensors.items():
            self.quality[sid] = SensorQuality(sid, s)
        self.buf = {sid: deque(maxlen=TM["window_s"]) for sid in self.sim.sensors}
        self.det = {aid: AssetDetector(aid, {s["variable"]: s for s in a["sensors"]},
                                       models.get(aid) or models[a["type"]], TM)
                    for aid, a in ASSETS.items()}
        self.diag = {t: Diagnoser(t, v, KB) for t, v in TYPES.items()}
        self.state = {aid: "HEALTHY" for aid in ASSETS}
        self.alerts = {}      # asset_id -> alert dict (solo una alerta mecánica activa por activo)
        self.log = []
        # para comprobar los criterios al final
        self.first_alert = {}      # asset_id -> t de la primera alerta
        self.first_diag = {}       # (asset_id, modo) -> (t, confianza) primera vez identificado
        self.parents = {}          # asset_id -> conjunto de padres que ha tenido su alerta
        self.first_state = {}      # (asset_id, estado) -> t
        self.first_fault = {}      # sensor_id -> t del primer FAULT
        self.hi_zero = {}          # asset_id -> t en que HI llega a 0 (límite de alarma)

    def emit(self, t, msg):
        self.log.append((t, msg))

    def tick(self):
        t = self.sim.t
        for sid, v in self.sim.step().items():
            if v is None:
                continue
            for kind, code in self.quality[sid].on_value(t, v):
                self.emit(t, f"[CALIDAD] {sid}: {kind} {code}")
                if kind == "FAULT":
                    self.first_fault.setdefault(sid, t)
                    self.buf[sid].clear()      # igual que twin.py: lo previo al fallo tampoco es fiable
            if self.quality[sid].status == "OK":
                self.buf[sid].append(v)
        for sid, q in self.quality.items():
            for kind, code in q.check_timeout(t, TM["sensor_timeout_s"]):
                self.emit(t, f"[CALIDAD] {sid}: {kind} {code}")
                self.first_fault.setdefault(sid, t)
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
            if ev.status == "OK" and ev.hi <= 0:
                self.hi_zero.setdefault(aid, t)
        if new_state != self.state[aid]:
            extra = ""
            if ev and ev.status == "OK":
                extra = f" HI={ev.hi:.2f} ETA={None if ev.eta_s is None else round(ev.eta_s)}s ({ev.eta_variable})"
            self.emit(t, f"[ESTADO] {aid}: {self.state[aid]} -> {new_state}{extra}")
            self.state[aid] = new_state
            self.first_state.setdefault((aid, new_state), t)
        if ev and ev.status == "OK" and ev.confirmed:
            self.update_alert(t, aid, ev)

    def update_alert(self, t, aid, ev):
        a_type = ASSETS[aid]["type"]
        symptoms = {v: d["symptom"] for v, d in ev.deviations.items()}
        dg = self.diag[a_type].diagnose(symptoms)
        pr = priority(dg["S"], dg["O"], dg["D"], aid, G, ev.hi, CFG["priority_thresholds"])
        parent = None
        if dg["failure_mode"] in SECONDARY:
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
        self.first_alert.setdefault(aid, t)
        self.parents.setdefault(aid, set()).add(parent)
        if dg["identified"]:
            self.first_diag.setdefault((aid, dg["failure_mode"]), (t, dg["confidence"]))


def run_scenario(models, name, scenario, asset, sensor=None, ramp=240, pre=60, dur=420, seed=7, repair_at=None,
                 quiet=False):
    p = Pipeline(models, seed)
    for _ in range(pre):
        p.tick()
    p.t0 = p.sim.t                     # instante de la inyección
    p.sim.inject(scenario, asset, sensor, ramp)
    p.emit(p.sim.t, f">>> INYECCIÓN {scenario} en {asset}{'/' + sensor if sensor else ''} (rampa {ramp}s)")
    for k in range(dur):
        if repair_at is not None and k == repair_at:
            p.sim.repair(asset)
            p.emit(p.sim.t, f">>> REPARACIÓN {asset}")
        p.tick()
    if not quiet:
        print(f"\n===== {name} =====")
        for t, msg in p.log:
            print(f"t={int(t - pre):+5d}s  {msg}")
    return p


def check_criteria(fp, runs):
    """Criterios de aceptación. fp = pipeline de 60 min normales; runs = [(escenario, activo, sensor, p)]."""
    res = []   # (criterio, escenario, ok, detalle)
    if fp is not None:
        n = len(fp.first_alert)
        res.append(("C1", "60 min normales", n == 0, f"{n} alertas mecánicas"))
    for sc, asset, sensor, p in runs:
        if sensor is None and sc != "COMM_LOSS":                  # escenarios mecánicos
            fa = p.first_alert.get(asset)
            fa = None if fa is None else fa - p.t0
            res.append(("C2", sc, fa is not None and fa <= 60, f"primera alerta a {fa} s"))
            d = p.first_diag.get((asset, sc))
            ok = fa is not None and d is not None and d[1] >= 0.75 and d[0] - p.t0 - fa <= 60
            res.append(("C3", sc, ok, "no identificado" if d is None else f"diagnóstico a {d[0] - p.t0} s (conf {d[1]})"))
            if sc in ("PUMP_IMPELLER_WEAR", "PUMP_FILTER_CLOGGING"):    # bajan el caudal -> cascada a las CNC
                cnc = [a for a in ASSETS if a != asset and a in p.parents]
                ok = len(cnc) > 0 and all(p.parents[a] == {asset} for a in cnc)
                res.append(("C4", sc, ok, f"alertas secundarias de {asset}: {cnc}"))
        else:                                                      # sensor / comunicación
            if sc == "COMM_LOSS":
                det = p.first_state.get((asset, "OFFLINE"))
            else:
                det = p.first_fault.get(sensor)
            det = None if det is None else det - p.t0
            n_mech = len(p.first_alert)
            res.append(("C5", sc, det is not None and det <= 10 and n_mech == 0,
                        f"detectado a {det} s, {n_mech} alertas mecánicas"))
    return res


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("scenarios", nargs="*", default=["all"])
    ap.add_argument("-q", action="store_true", dest="quiet")
    ap.add_argument("--model", choices=["t2q", "iforest"], default="t2q")
    opts = ap.parse_args()
    quiet, which = opts.quiet, opts.scenarios

    models = train_models(opts.model)
    print(f"Modelo {opts.model}:", {t: round(m.threshold, 4) for t, m in models.items()})

    # Falsos positivos: 60 min de operación normal con otra semilla
    fp = Pipeline(models, seed=99)
    for _ in range(3600):
        fp.tick()
    print("Falsos positivos en 60 min normales:", [m for _, m in fp.log] or "ninguno")

    runs = []
    for name, sc, asset, sensor, ramp in SCENARIOS:
        if "all" in which or sc in which:
            p = run_scenario(models, name, sc, asset, sensor, ramp,
                             dur=300 if ramp == 0 else 420, repair_at=200 if ramp == 0 else None, quiet=quiet)
            runs.append((sc, asset, sensor, p))

    print("\n===== Criterios de aceptación =====")
    results = check_criteria(fp, runs)
    for crit, sc, ok, detail in results:
        print(f"  {'OK  ' if ok else 'FALLO'} {crit} {sc:<22} {detail}")
    fails = sum(1 for r in results if not r[2])
    print(f"{len(results) - fails}/{len(results)} criterios cumplidos")
    sys.exit(1 if fails else 0)
