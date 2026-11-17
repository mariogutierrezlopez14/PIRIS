"""Test de tools/skab_eval.py (M6) con ficheros falsos con el formato de SKAB."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
import skab_eval  # noqa: E402

COLS = ["Accelerometer1RMS", "Accelerometer2RMS", "Current", "Pressure", "Temperature", "Thermocouple",
        "Voltage", "Volume Flow RateRMS"]
BASE = np.array([0.21, 0.27, 1.9, 0.38, 70.0, 26.0, 230.0, 32.0])


def write_csv(path, X, y=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = ["datetime", *COLS] + (["anomaly", "changepoint"] if y is not None else [])
    lines = [";".join(header)]
    for i, row in enumerate(X):
        cells = [f"2020-03-09 10:00:{i % 60:02d}", *[f"{v:.5f}" for v in row]]
        if y is not None:
            cells += [str(float(y[i])), "0.0"]
        lines.append(";".join(cells))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_skab_eval_detects_obvious_anomaly(tmp_path):
    rng = np.random.default_rng(0)
    write_csv(tmp_path / "data" / "anomaly-free" / "anomaly-free.csv", BASE + rng.normal(0, BASE * 0.01, (3000, 8)))
    X = BASE + rng.normal(0, BASE * 0.01, (1000, 8))
    y = np.zeros(1000, dtype=int)
    y[500:700] = 1
    X[500:700, 0] *= 2.5            # mucha más vibración
    X[500:700, 7] *= 0.6            # menos caudal
    write_csv(tmp_path / "data" / "valve1" / "0.csv", X, y)

    r = skab_eval.evaluate(str(tmp_path))
    assert r["files"] == 1
    assert r["recall"] > 0.8 and r["precision"] > 0.8
    assert "Resultados" in skab_eval.report(r)
