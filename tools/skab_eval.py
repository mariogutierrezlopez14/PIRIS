"""Evaluación offline del detector de PIRIS en SKAB con el protocolo del propio benchmark.

SKAB (Skoltech Anomaly Benchmark) son datos reales de un banco de ensayo con una bomba de agua y 8 sensores a
1 Hz, con las anomalías etiquetadas. Sirve para no validar solo con nuestro simulador (si cambia, conviene reentrenar).

Descargar el dataset (no se sube al repo, data/ está en .gitignore):
    git clone --depth 1 https://github.com/waico/SKAB data/skab
Uso:
    python tools/skab_eval.py            -> docs/skab_informe.md

Protocolo (el de SKAB, core/utils.py: train_test_split(train_size=400, shuffle=False)), para poder comparar con
su leaderboard:
- Cada experimento se calibra con sus 400 primeras muestras y se evalúa el resto.
- Cadencia de PIRIS: cada 5 s se puntúan los últimos 30 s, con persistencia 3/6 (3 evaluaciones anómalas
  confirman, 6 normales despejan). Cada muestra toma la última decisión anterior (es causal).
- Métricas del benchmark, por muestra: F1 = TP / (TP + (FN + FP)/2), FAR = FP / (FP + TN), MAR = FN / (FN + TP).
Detectores:
- «IF global»: Isolation Forest entrenado con anomaly-free.csv, que es otra sesión del banco (sin calibración local).
- «IF local»: el mismo Isolation Forest, calibrado con las 400 muestras de cada experimento.
- «T²+Q local»: PCA T²+Q calibrado con las 400 muestras de cada experimento (el detector de PIRIS).
No se usa la puerta de desviación de ingeniería de la demo (|d| ≥ 0.05): SKAB no da nominales ni límites.
"""
import argparse
import csv
import glob
import os
import sys
from datetime import datetime

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
from app.detection import AssetTypeModel, train_model, train_t2q, window_features  # noqa: E402

N_CAL, WINDOW, STEP, ON, OFF = 400, 30, 5, 3, 6
MULTS = (0.9, 1.0, 1.1, 1.5)            # umbral x multiplicador: sensibilidad del punto de trabajo
DETECTORS = ("IF global", "IF local", "T²+Q local")
# README de SKAB, «Proposed Leaderboard — Outlier detection problem»: (detector, F1, FAR %, MAR %)
LEADERBOARD = [("Conv-AE (el mejor)", 0.78, 13.55, 28.02), ("MSET", 0.78, 39.73, 14.13),
               ("T²+Q (PCA)", 0.76, 26.62, 24.92), ("Isolation Forest", 0.29, 2.56, 82.89)]


def read_csv(path):
    """Devuelve (nombres de variables, matriz de valores, etiquetas o None). SKAB usa ';' como separador."""
    with open(path, encoding="utf-8") as fh:
        rows = [r for r in csv.reader(fh, delimiter=";") if r]
    header = rows[0]
    cols = [i for i, h in enumerate(header) if h not in ("datetime", "anomaly", "changepoint")]
    # window_features calcula la desviación típica de las variables con "vib" en el nombre -> acelerómetros
    names = [header[i].replace("Accelerometer", "vib_acc") for i in cols]
    X = np.array([[float(r[i]) for i in cols] for r in rows[1:]])
    y = None
    if "anomaly" in header:
        j = header.index("anomaly")
        y = np.array([int(float(r[j])) for r in rows[1:]])
    return names, X, y


def window(X, names, end):
    """Ventana de WINDOW muestras que termina en `end` (incluida), como en la demo."""
    return {n: X[end - WINDOW + 1:end + 1, k] for k, n in enumerate(names)}


def window_scores(model, X, names, ends):
    if isinstance(model, AssetTypeModel):          # Isolation Forest por lotes: mucho más rápido
        return -model.model.score_samples(np.array([window_features(window(X, names, e), names) for e in ends]))
    return np.array([model.score_window(window(X, names, e)) for e in ends])


def train_iforest(X, names):
    return train_model(np.array([window_features(window(X, names, e), names)
                                 for e in range(WINDOW - 1, len(X), STEP)]), names)


def persist(raw):
    """Persistencia de AssetDetector: ON anómalas seguidas confirman y OFF normales seguidas despejan."""
    out, on, a, b = [], False, 0, 0
    for r in raw:
        a, b = (a + 1, 0) if r else (0, b + 1)
        if not on and a >= ON:
            on = True
        elif on and b >= OFF:
            on = False
        out.append(on)
    return np.array(out, dtype=bool)


def metrics(c):
    tp, fp, fn, tn = c
    return {"f1": tp / (tp + (fn + fp) / 2) if tp + fn + fp else 0.0,
            "far": 100 * fp / (fp + tn) if fp + tn else 0.0,
            "mar": 100 * fn / (fn + tp) if fn + tp else 0.0}


def evaluate(skab_dir, mults=MULTS):
    data = os.path.join(skab_dir, "data")
    names, X_free, _ = read_csv(os.path.join(data, "anomaly-free", "anomaly-free.csv"))
    if_global = train_iforest(X_free, names)
    files = [f for f in sorted(glob.glob(os.path.join(data, "*", "*.csv"))) if "anomaly-free" not in f]
    counts = {}                                    # (detector, multiplicador, grupo) -> [tp, fp, fn, tn]
    points = anomalous = 0

    def add(key, pred, lab):
        c = counts.setdefault(key, [0, 0, 0, 0])
        c[0] += int(np.sum(pred & lab)); c[1] += int(np.sum(pred & ~lab))   # noqa: E702
        c[2] += int(np.sum(~pred & lab)); c[3] += int(np.sum(~pred & ~lab))  # noqa: E702

    for path in files:
        group = os.path.basename(os.path.dirname(path))
        _, X, y = read_csv(path)
        lab = y[N_CAL:] == 1
        points, anomalous = points + len(lab), anomalous + int(lab.sum())
        ends = np.arange(N_CAL, len(X), STEP)
        models = {"IF global": if_global, "IF local": train_iforest(X[:N_CAL], names),
                  "T²+Q local": train_t2q(X[:N_CAL], names, WINDOW)}
        for name, m in models.items():
            scores = window_scores(m, X, names, ends)
            for k in mults:
                pred = np.repeat(persist(scores > k * m.threshold), STEP)[:len(lab)]
                for g in (group, "total"):
                    add((name, k, g), pred, lab)
        for g in (group, "total"):
            add(("Siempre anomalía", 1.0, g), np.ones(len(lab), dtype=bool), lab)
    results = {key: metrics(c) | {"tp": c[0], "fp": c[1], "fn": c[2], "tn": c[3]} for key, c in counts.items()}
    groups = sorted({k[2] for k in counts if k[2] != "total"})
    return {"files": len(files), "points": points, "anomalous": anomalous, "groups": groups, "mults": list(mults),
            "results": results}


def report(r):
    res = r["results"]
    L = ["# Evaluación del detector de PIRIS en SKAB (protocolo del benchmark)", "",
         f"_Generado con `python tools/skab_eval.py` el {datetime.now():%Y-%m-%d}._", "",
         "**Objetivo.** Probar el detector con datos reales de otro grupo, con el mismo protocolo y las mismas "
         "métricas que el benchmark, para poder compararlo con su leaderboard.", "",
         f"**Datos.** SKAB: banco de ensayo con una bomba de agua y 8 sensores a 1 Hz. {r['files']} experimentos con "
         f"anomalías etiquetadas; se evalúan {r['points']} muestras, de las que {r['anomalous']} "
         f"({100 * r['anomalous'] / r['points']:.0f} %) son anómalas.", "",
         f"**Método.** Cada experimento se calibra con sus {N_CAL} primeras muestras y se evalúa el resto. Cada "
         f"{STEP} s se puntúan los últimos {WINDOW} s y se aplica la persistencia de la demo ({ON}/{OFF}). "
         "F1 = TP / (TP + (FN + FP)/2), FAR = FP / (FP + TN), MAR = FN / (FN + TP), por muestra.", "",
         "## Resultados (total)", "", "| Detector | F1 | FAR | MAR |", "|---|---|---|---|"]
    labels = {"Siempre anomalía": "Marcar siempre «anomalía» (referencia)",
              "IF global": "Isolation Forest entrenado con `anomaly-free.csv` (otra sesión)",
              "IF local": "Isolation Forest calibrado en cada experimento",
              "T²+Q local": "**T²+Q (PCA) calibrado en cada experimento (PIRIS)**"}
    for d in ("Siempre anomalía", *DETECTORS):
        m = res[(d, 1.0, "total")]
        L.append(f"| {labels[d]} | {m['f1']:.2f} | {m['far']:.1f} % | {m['mar']:.1f} % |")
    for name, f1, far, mar in LEADERBOARD:
        L.append(f"| Leaderboard SKAB: {name} | {f1:.2f} | {far:.1f} % | {mar:.1f} % |")
    L += ["", "Las filas del leaderboard usan el mismo reparto y las mismas métricas, pero puntúan cada muestra cruda en "
          "lugar de ventanas de 30 s.", "", "## Por grupo de experimentos", "",
          "| Detector | " + " | ".join(r["groups"]) + " |", "|---|" + "---|" * len(r["groups"])]
    for d in DETECTORS:
        cells = [f"F1 {res[(d, 1.0, g)]['f1']:.2f} · FAR {res[(d, 1.0, g)]['far']:.0f} % · "
                 f"MAR {res[(d, 1.0, g)]['mar']:.0f} %" for g in r["groups"]]
        L.append(f"| {d} | " + " | ".join(cells) + " |")
    L += ["", "## Sensibilidad al umbral (umbral x multiplicador)", "",
          "| Detector | " + " | ".join(f"x{k:g}" for k in r["mults"]) + " |", "|---|" + "---|" * len(r["mults"])]
    for d in DETECTORS:
        cells = [f"FAR {res[(d, k, 'total')]['far']:.0f} % · MAR {res[(d, k, 'total')]['mar']:.0f} %"
                 for k in r["mults"]]
        L.append(f"| {d} | " + " | ".join(cells) + " |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skab", default=os.path.join(ROOT, "data", "skab"))
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "skab_informe.md"))
    args = ap.parse_args()
    if not os.path.exists(os.path.join(args.skab, "data", "anomaly-free", "anomaly-free.csv")):
        sys.exit(f"No encuentro SKAB en {args.skab}. Descárgalo con: "
                 "git clone --depth 1 https://github.com/waico/SKAB data/skab")
    r = evaluate(args.skab)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(report(r))
    for d in ("Siempre anomalía", *DETECTORS):
        m = r["results"][(d, 1.0, "total")]
        print(f"{d:18s} F1 {m['f1']:.2f} · FAR {m['far']:5.1f} % · MAR {m['mar']:5.1f} %")
    print(f"-> {args.out}")
