"""Evaluación offline del Isolation Forest de la demo en el dataset SKAB (tarea M6).

SKAB (Skoltech Anomaly Benchmark) son datos reales de un banco de ensayo con una bomba de agua y 8 sensores a
1 Hz, con las anomalías etiquetadas. Sirve para no validar solo con nuestro simulador (riesgo del §14).

Descargar el dataset (no se sube al repo, data/ está en .gitignore):
    git clone --depth 1 https://github.com/waico/SKAB data/skab
Uso:
    python tools/skab_eval.py            -> docs/skab_informe.md

Se usa el mismo detector que en la demo: ventanas de 30 muestras cada 5, media de cada variable + desviación
típica de las vibraciones, IsolationForest de 200 árboles y umbral en el percentil 99.5 del entrenamiento.
Se entrena con anomaly-free.csv y se evalúa en el resto de ficheros. Cada ventana se etiqueta como anómala si
su última muestra lo es.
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
from app.detection import train_model, window_features  # noqa: E402

WINDOW, STEP = 30, 5


def read_csv(path):
    """Devuelve (nombres de variables, matriz de valores, etiquetas o None). SKAB usa ';' como separador."""
    with open(path, encoding="utf-8") as fh:
        rows = list(csv.reader(fh, delimiter=";"))
    header = rows[0]
    cols = [i for i, h in enumerate(header) if h not in ("datetime", "anomaly", "changepoint")]
    # window_features calcula la desviación típica de las variables con "vib" en el nombre -> acelerómetros
    names = [header[i].replace("Accelerometer", "vib_acc") for i in cols]
    X = np.array([[float(r[i]) for i in cols] for r in rows[1:] if r])
    y = None
    if "anomaly" in header:
        j = header.index("anomaly")
        y = np.array([int(float(r[j])) for r in rows[1:] if r])
    return names, X, y


def windows(X, names):
    """Features de cada ventana y el índice de su última muestra."""
    ends = list(range(WINDOW, len(X) + 1, STEP))
    F = [window_features({n: X[e - WINDOW:e, k] for k, n in enumerate(names)}, names) for e in ends]
    return np.array(F), np.array(ends) - 1


def evaluate(skab_dir):
    data = os.path.join(skab_dir, "data")
    names, X_free, _ = read_csv(os.path.join(data, "anomaly-free", "anomaly-free.csv"))
    F_free, _ = windows(X_free, names)
    model = train_model(F_free, names)

    tp = fp = fn = tn = 0
    files = [f for f in sorted(glob.glob(os.path.join(data, "*", "*.csv"))) if "anomaly-free" not in f]
    for path in files:
        _, X, y = read_csv(path)
        F, last = windows(X, names)
        pred = -model.model.score_samples(F) > model.threshold
        label = y[last] == 1
        tp += int(np.sum(pred & label))
        fp += int(np.sum(pred & ~label))
        fn += int(np.sum(~pred & label))
        tn += int(np.sum(~pred & ~label))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"files": len(files), "windows": tp + fp + fn + tn, "anomalous": tp + fn, "train_windows": len(F_free),
            "threshold": model.threshold, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": precision, "recall": recall, "f1": f1}


def report(r):
    return f"""# Evaluación del detector de PIRIS en SKAB

_Generado con `python tools/skab_eval.py` el {datetime.now():%Y-%m-%d}._

**Objetivo.** Probar el detector de la demo con datos reales de otro grupo y no solo con nuestro simulador.

**Datos.** SKAB (Skoltech Anomaly Benchmark): banco de ensayo con una bomba de agua, válvulas y 8 sensores a 1 Hz
(acelerómetros, corriente, presión, temperaturas, tensión y caudal). Se han usado {r['files']} experimentos con
anomalías etiquetadas (cierre de válvulas, cavitación, desequilibrio del rotor, etc.).

**Método.** El mismo detector que en la demo: ventanas de 30 s cada 5 s, media de cada variable + desviación típica
de los acelerómetros, Isolation Forest (200 árboles) y umbral en el percentil 99.5. Se entrena con
`anomaly-free.csv` ({r['train_windows']} ventanas, umbral {r['threshold']:.3f}) y se evalúa en {r['windows']}
ventanas, de las que {r['anomalous']} son anómalas. No se usa la puerta de desviación de ingeniería de la demo
(|d| ≥ 0.05) porque SKAB no da valores nominales ni límites de alarma.

## Resultados

| Precision | Recall | F1 |
|---|---|---|
| {r['precision']:.2f} | {r['recall']:.2f} | **{r['f1']:.2f}** |

Matriz de confusión (ventanas): TP {r['tp']} · FP {r['fp']} · FN {r['fn']} · TN {r['tn']}.

## Conclusiones

_Rellenar después de ejecutar: comparar con los resultados de referencia del repositorio de SKAB y comentar
las limitaciones (sin puerta de ingeniería, un solo tipo de máquina)._
"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skab", default=os.path.join(ROOT, "data", "skab"))
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "skab_informe.md"))
    args = ap.parse_args()
    if not os.path.exists(os.path.join(args.skab, "data", "anomaly-free", "anomaly-free.csv")):
        sys.exit(f"No encuentro SKAB en {args.skab}. Descárgalo con: "
                 "git clone --depth 1 https://github.com/waico/SKAB data/skab")
    r = evaluate(args.skab)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(report(r))
    print(f"Precision {r['precision']:.2f} · Recall {r['recall']:.2f} · F1 {r['f1']:.2f} -> {args.out}")
