"""Entrena un Isolation Forest por tipo de activo con datos normales del simulador.

Uso: python -m app.training.train --data data/normal.csv --out models
Genera models/PUMP.joblib y models/CNC.joblib (objetos AssetTypeModel con su umbral).
Las ventanas se construyen EXACTAMENTE igual que en ejecución: últimos `window_s` valores cada `eval_period_s`.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
import yaml

from app.detection import train_model, window_features


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/plant_config.yaml")
    ap.add_argument("--data", default="data/normal.csv")
    ap.add_argument("--out", default="models")
    args = ap.parse_args()

    cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
    tm = cfg["timing"]
    with open(args.data, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    X = defaultdict(list)
    variables_by_type = {}
    for a in cfg["assets"]:
        variables = [s["variable"] for s in a["sensors"]]
        variables_by_type[a["type"]] = variables
        series = {v: np.array([float(r[f'{a["id"]}-{v}']) for r in rows]) for v in variables}
        for end in range(tm["window_s"], len(rows) + 1, tm["eval_period_s"]):
            window = {v: series[v][end - tm["window_s"]:end] for v in variables}
            X[a["type"]].append(window_features(window, variables))

    Path(args.out).mkdir(parents=True, exist_ok=True)
    for asset_type, feats in X.items():
        m = train_model(np.array(feats), variables_by_type[asset_type])
        joblib.dump(m, Path(args.out) / f"{asset_type}.joblib")
        print(f"{asset_type}: {len(feats)} ventanas, umbral={m.threshold:.4f}")


if __name__ == "__main__":
    main()
