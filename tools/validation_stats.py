"""Estadísticas de validación del detector (falsos positivos/negativos, diagnóstico y alternativas).

Uso (desde la raíz del repo):  python tools/validation_stats.py [--skab data/skab]
                               -> docs/validacion.md y docs/validacion.json
Tarda unos 15 min. SKAB solo se incluye si está descargado (ver tools/skab_eval.py).

Detector evaluado: PCA T²+Q calibrado en cada activo. Las alternativas (Isolation Forest por tipo, LOF, etc.) se
comparan cambiando un solo elemento cada vez.
- Entrenamiento: 60 min simulados de operación normal (semilla 1).
- Normal: 10 h con semillas que no se usan al entrenar, 4 activos -> 40 horas-activo.
- Fallos: 5 modos mecánicos x 10 semillas = 50 ejecuciones, rampa de 240 s, un fallo cada vez.
  El instante de inyección cambia con la semilla.
- Una evaluación (cada 5 s) es positiva si el activo tiene un fallo inyectado, aunque la severidad sea aún ~0.
  Las CNC que sufren la cascada de la bomba no cuentan ni como positivas ni como negativas.
- Se usa el AssetDetector real; solo se calculan los scores por lotes para ir más rápido.
"""
import argparse
import json
import os
import sys
import time
from collections import deque

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.decomposition import PCA
from sklearn.neighbors import LocalOutlierFactor
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skab_eval  # noqa: E402
from replay import ASSETS, CFG, KB, ROOT, TM, TYPES, VARS, Diagnoser, collect_series, collect_windows  # noqa: E402

from app.detection import AssetDetector, train_t2q, window_features  # noqa: E402
from sim.model import PlantModel  # noqa: E402

RAMP, N_SEEDS = 240, 10
MODES = [("PUMP_IMPELLER_WEAR", "PUMP"), ("PUMP_BEARING_WEAR", "PUMP"), ("PUMP_FILTER_CLOGGING", "PUMP"),
         ("CNC_TOOL_WEAR", "CNC"), ("CNC_SPINDLE_BEARING", "CNC")]
CASCADE = {"PUMP_IMPELLER_WEAR", "PUMP_FILTER_CLOGGING"}       # bajan el caudal y afectan a las CNC


# ---------------- datos ----------------
def record(seed, seconds, window, fault=None, pre=0):
    """Lista de (t, {activo: (features, ventana)}) cada 5 s."""
    m = PlantModel(CFG, seed=seed)
    buf = {s: deque(maxlen=window) for s in m.sensors}
    rec = []
    for k in range(pre + seconds):
        if fault and k == pre:
            m.inject(fault[0], fault[1], None, RAMP)
        t = m.t
        for s, v in m.step().items():
            if v is not None:                      # mensaje perdido
                buf[s].append(v)
        if int(t) % TM["eval_period_s"] == 0 and t >= window:
            row = {}
            for aid in ASSETS:
                w = {v: np.array(buf[f"{aid}-{v}"]) for v in VARS[aid]}
                row[aid] = (window_features(w, VARS[aid]), w)
            rec.append((t, row))
    return rec


def dataset(window=30):
    normal = [record(100 + i, 3600, window) for i in range(N_SEEDS)]
    faults = []
    for mode, ty in MODES:
        for i in range(N_SEEDS):
            aid = "P-01" if ty == "PUMP" else f"CNC-0{1 + i % 3}"
            pre = 60 + 7 * i
            faults.append((mode, aid, pre, record(200 + i, RAMP + 180, window, (mode, aid), pre)))
    return normal, faults


# ---------------- modelos: fit(X) -> función de score (mayor = más anómalo) ----------------
def iforest(n=200):
    def fit(X):
        m = IsolationForest(n_estimators=n, random_state=42).fit(X)
        return lambda Z: -m.score_samples(Z)
    return fit


def lof(X):
    m = make_pipeline(StandardScaler(), LocalOutlierFactor(novelty=True)).fit(X)
    return lambda Z: -m.score_samples(Z)


def ocsvm(X):
    m = make_pipeline(StandardScaler(), OneClassSVM(nu=0.005)).fit(X)
    return lambda Z: -m.score_samples(Z)


def pca_residual(X):
    s = StandardScaler().fit(X)
    p = PCA(0.9).fit(s.transform(X))

    def score(Z):
        z = s.transform(Z)
        return ((z - p.inverse_transform(p.transform(z))) ** 2).sum(1)
    return score


def autoencoder(X):
    s = StandardScaler().fit(X)
    z = s.transform(X)
    m = MLPRegressor(hidden_layer_sizes=(16, X.shape[1] // 2, 16), activation="tanh", max_iter=800,
                     random_state=0).fit(z, z)
    return lambda Z: ((s.transform(Z) - m.predict(s.transform(Z))) ** 2).sum(1)


def always(_):
    return lambda Z: np.ones(len(Z))          # sin modelo: solo decide la puerta de desviación


def build(fit, train, q=0.995):
    """Un modelo por tipo de activo sobre las features de ventana: {tipo: (score(filas), umbral)}."""
    out = {}
    for ty, X in train.items():
        f = fit(X)
        out[ty] = (lambda rows, f=f: f(np.array([r[0] for r in rows])),
                   float(np.quantile(f(X), q)) if fit is not always else 0.0)
    return out


def build_t2q(series, margin=2.0):
    """PCA T²+Q calibrado en cada activo sobre las muestras a 1 Hz: {activo: (score(filas), umbral 1)}."""
    models = {aid: train_t2q(X, VARS[aid], TM["window_s"], margin=margin) for aid, X in series.items()}
    return {aid: (lambda rows, m=m: np.array([m.score_window(r[1]) for r in rows]), m.threshold)
            for aid, m in models.items()}


# ---------------- evaluación ----------------
class Scores:
    """Sustituye a AssetTypeModel: devuelve el score ya calculado."""
    def __init__(self, variables, threshold):
        self.variables, self.threshold, self.value = variables, threshold, 0.0

    def score_window(self, _):
        return self.value


def run(rec, models, tm, aid):
    a = ASSETS[aid]
    fn, thr = models.get(aid) or models[a["type"]]
    scores = fn([row[aid] for _, row in rec])
    stub = Scores(VARS[aid], thr)
    det = AssetDetector(aid, {s["variable"]: s for s in a["sensors"]}, stub, tm)
    evs = []
    for (t, row), s in zip(rec, scores):
        stub.value = float(s)
        evs.append(det.evaluate(t, row[aid][1], False))
    return evs


def evaluate(models, tm, data, diagnosers=None):
    normal, faults = data
    c = dict(tp=0, fp=0, fn=0, tn=0)
    alarms = fn_after = 0
    for rec in normal:
        for aid in ASSETS:
            on = [e.confirmed for e in run(rec, models, tm, aid)]
            c["fp"] += sum(on)
            c["tn"] += len(on) - sum(on)
            alarms += sum(b and not a for a, b in zip([False] + on, on))
    runs = []
    for mode, aid, pre, rec in faults:
        for o in ASSETS:
            if o != aid and mode in CASCADE:
                continue
            evs = run(rec, models, tm, o)
            if o != aid:
                c["fp"] += sum(e.confirmed for e in evs)
                c["tn"] += sum(not e.confirmed for e in evs)
                continue
            before = [e for e in evs if e.t <= pre]
            after = [e for e in evs if e.t > pre]
            c["fp"] += sum(e.confirmed for e in before)
            c["tn"] += sum(not e.confirmed for e in before)
            c["tp"] += sum(e.confirmed for e in after)
            c["fn"] += sum(not e.confirmed for e in after)
            first = next((e.t - pre for e in after if e.confirmed), None)
            fn_after += sum(not e.confirmed for e in after if first is not None and e.t - pre > first)
            limit = next((e.t - pre for e in after if e.hi <= 0), None)
            r = dict(mode=mode, first=first, limit=limit)
            if diagnosers:
                seq = []
                for e in after:
                    if e.confirmed:
                        d = diagnosers[ASSETS[aid]["type"]].diagnose({v: x["symptom"] for v, x in e.deviations.items()})
                        seq.append((e.t - pre, "unknown" if not d["identified"] else
                                    "ok" if d["failure_mode"] == mode else "wrong"))
                r["dx"] = {k: sum(x == k for _, x in seq) for k in ("ok", "unknown", "wrong")}
                r["first_ok"] = next((t for t, x in seq if x == "ok"), None)
                r["eta_err"] = [e.eta_s - (limit - (e.t - pre)) for e in after
                                if e.confirmed and e.eta_s and limit and e.t - pre < limit]
            runs.append(r)
    first = [r["first"] for r in runs if r["first"] is not None]
    lead = [r["limit"] - r["first"] for r in runs if r["first"] is not None and r["limit"] is not None]
    P = c["tp"] / (c["tp"] + c["fp"])
    R = c["tp"] / (c["tp"] + c["fn"])
    return dict(**c, precision=P, recall=R, f1=2 * P * R / (P + R), far=c["fp"] / (c["fp"] + c["tn"]),
                false_alarms=alarms, asset_hours=len(normal) * len(ASSETS), detected=len(first), n_runs=len(runs),
                fn_after_first=fn_after, first_median=float(np.median(first)), first_max=max(first),
                lead_median=float(np.median(lead)), lead_min=min(lead), runs=runs)


def ms_per_eval(models, row, n=300):
    f = (models.get("P-01") or models["PUMP"])[0]
    x = [row]
    f(x)
    t0 = time.perf_counter()
    for _ in range(n):
        f(x)
    return 1000 * (time.perf_counter() - t0) / n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skab", default=os.path.join(ROOT, "data", "skab"))
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "validacion"))
    args = ap.parse_args()

    series = collect_series(PlantModel(CFG, seed=1), 3600)
    train = collect_windows(PlantModel(CFG, seed=1), 3600)          # features de ventana, para las alternativas
    data = dataset()
    base_models = build_t2q(series)
    dg = {t: Diagnoser(t, v, KB) for t, v in TYPES.items()}
    out = {"train_samples": len(series["P-01"])}
    base = evaluate(base_models, TM, data, dg)
    out["base"] = base
    out["modes"] = {}
    for mode, _ in MODES:
        R = [r for r in base["runs"] if r["mode"] == mode]
        out["modes"][mode] = dict(first=float(np.median([r["first"] for r in R])),
                                  diagnosis=float(np.median([r["first_ok"] for r in R])),
                                  limit=float(np.median([r["limit"] for r in R])),
                                  dx={k: sum(r["dx"][k] for r in R) for k in ("ok", "unknown", "wrong")})
    err = np.array([x for r in base["runs"] for x in r["eta_err"]])
    out["eta"] = dict(n=len(err), mae=float(np.abs(err).mean()), bias=float(err.mean()))

    variants = {}

    def add(name, models, tm=TM, d=data):
        r = evaluate(models, tm, d)
        r["ms"] = ms_per_eval(models, d[0][0][0][1]["P-01"])
        r.pop("runs")
        variants[name] = r
        print(f"{name:32s} falsas alarmas {r['false_alarms']:4d} · mediana {r['first_median']:.0f} s · máx. "
              f"{r['first_max']:.0f} s · detectados {r['detected']}/{r['n_runs']} · {r['ms']:.2f} ms", flush=True)

    add("T²+Q por activo (PIRIS)", base_models)
    add("Isolation Forest por tipo", build(iforest(), train))
    for name, f in (("LOF por tipo", lof), ("One-Class SVM por tipo", ocsvm), ("Residuo PCA por tipo", pca_residual),
                    ("Autoencoder por tipo", autoencoder)):
        add(name, build(f, train))
    add("Sin modelo (solo puerta)", build(always, train))
    add("Límites SCADA (|d| >= 1)", build(always, train), {**TM, "min_deviation_gate": 1.0, "persistence_evals": 1})
    add("Sin puerta de desviación", base_models, {**TM, "min_deviation_gate": 0.0})
    for p in (1, 2, 5):
        add(f"Persistencia {p}", base_models, {**TM, "persistence_evals": p})
    for m in (1.5, 3.0):
        add(f"Margen de los límites x{m:g}", build_t2q(series, m))
    for mins in (10, 120):
        add(f"Entrenamiento {mins} min", build_t2q(collect_series(PlantModel(CFG, seed=1), 60 * mins)))
    for w in (15, 60):
        TM["window_s"] = w                     # train_t2q y dataset la leen de TM
        add(f"Ventana {w} s", build_t2q(series), {**TM}, dataset(w))
    TM["window_s"] = 30
    out["variants"] = variants

    if os.path.exists(os.path.join(args.skab, "data", "anomaly-free", "anomaly-free.csv")):
        s = skab_eval.evaluate(args.skab)
        out["skab"] = {f"{d} x{k:g} {g}": v for (d, k, g), v in s["results"].items()}
        out["skab_md"] = skab_eval.report(s)

    base.pop("runs")
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out + ".json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    with open(args.out + ".md", "w", encoding="utf-8") as fh:
        fh.write(report(out))
    print(f"Escrito {args.out}.md")


def report(o):
    b = o["base"]
    L = ["# Validación del detector", "", "Generado con `python tools/validation_stats.py`. Alcance: rampa de 240 s, un "
         "fallo mecánico cada vez, modelo entrenado con 60 min simulados.", "",
         "## Simulador (T²+Q por activo)", "", "| TP | FP | FN | TN | Precision | Recall | F1 | FAR |", "|---|---|---|---|---|---|---|---|",
         f"| {b['tp']} | {b['fp']} | {b['fn']} | {b['tn']} | {b['precision']:.4f} | {b['recall']:.4f} | {b['f1']:.3f} | {b['far']:.5f} |", "",
         f"Fallos detectados: {b['detected']}/{b['n_runs']}. Falsas alarmas: {b['false_alarms']} en {b['asset_hours']} "
         f"horas-activo. FN después de la primera alerta: {b['fn_after_first']}. "
         f"ETA: MAE {o['eta']['mae']:.1f} s, sesgo {o['eta']['bias']:+.1f} s ({o['eta']['n']} predicciones).", "",
         "| Modo (mediana de 10) | Primera alerta | Diagnóstico | Límite de alarma | Diagnósticos ok / no identif. / mal |",
         "|---|---|---|---|---|"]
    for m, r in o["modes"].items():
        L.append(f"| {m} | {r['first']:.0f} s | {r['diagnosis']:.0f} s | {r['limit']:.0f} s | "
                 f"{r['dx']['ok']} / {r['dx']['unknown']} / {r['dx']['wrong']} |")
    L += ["", "## Alternativas", "", "| Variante | Falsas alarmas | FAR | Mediana 1.ª alerta | Máx. | Detectados | ms/evaluación |",
          "|---|---|---|---|---|---|---|"]
    for n, r in o["variants"].items():
        L.append(f"| {n} | {r['false_alarms']} | {r['far']:.4f} | {r['first_median']:.0f} s | {r['first_max']:.0f} s | "
                 f"{r['detected']}/{r['n_runs']} | {r['ms']:.2f} |")
    if "skab_md" in o:
        L += ["", o["skab_md"].replace("# Evaluación", "## Evaluación", 1)]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
