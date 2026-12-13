"""Entrena los modelos de detección con datos normales del simulador.

Uso: python -m app.training.train --data data/normal.csv --out models [--model t2q|iforest]
- t2q (por defecto): un PCA T²+Q calibrado en cada activo -> models/P-01.joblib, models/CNC-01.joblib, ...
- iforest: un Isolation Forest por tipo de activo -> models/PUMP.joblib, models/CNC.joblib (para comparar).
  Las ventanas se construyen EXACTAMENTE igual que en ejecución: últimos `window_s` valores cada `eval_period_s`.
Además escribe models/metadata.json. Antes borra los .joblib que hubiera, para no mezclar los dos tipos.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import sklearn
import yaml

from app.detection import train_model, train_t2q, window_features
from app.training.check import check_models


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/plant_config.yaml")
    ap.add_argument("--data", default="data/normal.csv")
    ap.add_argument("--out", default="models")
    ap.add_argument("--model", choices=["t2q", "iforest"], default="t2q")
    args = ap.parse_args(argv)

    cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
    tm = cfg["timing"]
    with open(args.data, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    # el CSV tiene que traer todos los sensores de la configuración
    columns = [f'{a["id"]}-{s["variable"]}' for a in cfg["assets"] for s in a["sensors"]]
    missing = [c for c in columns if c not in rows[0]]
    if missing:
        print(f"Faltan columnas en {args.data}: {missing}. Vuelve a generar los datos con sim.generate")
        return 1

    series = {a["id"]: {s["variable"]: np.array([float(r[f'{a["id"]}-{s["variable"]}']) for r in rows])
                        for s in a["sensors"]} for a in cfg["assets"]}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.joblib"):
        old.unlink()
    metadata = {"created_at": datetime.now().isoformat(timespec="seconds"), "model": args.model,
                "sklearn_version": sklearn.__version__, "rows": len(rows), "models": {}}

    if args.model == "t2q":
        for a in cfg["assets"]:
            variables = [s["variable"] for s in a["sensors"]]
            m = train_t2q(np.column_stack([series[a["id"]][v] for v in variables]), variables, tm["window_s"])
            joblib.dump(m, out / f'{a["id"]}.joblib')
            metadata["models"][a["id"]] = {"samples": len(rows), "components": int(m.pca.n_components_),
                                           "q_lim": round(m.q_lim, 4), "t2_lim": round(m.t2_lim, 4)}
            print(f'{a["id"]}: T²+Q con {m.pca.n_components_} componentes, Q_lím={m.q_lim:.3f}, T²_lím={m.t2_lim:.3f}')
    else:
        X = defaultdict(list)
        variables_by_type = {}
        for a in cfg["assets"]:
            variables = [s["variable"] for s in a["sensors"]]
            variables_by_type[a["type"]] = variables
            for end in range(tm["window_s"], len(rows) + 1, tm["eval_period_s"]):
                window = {v: series[a["id"]][v][end - tm["window_s"]:end] for v in variables}
                X[a["type"]].append(window_features(window, variables))
        for asset_type, feats in X.items():
            m = train_model(np.array(feats), variables_by_type[asset_type])
            joblib.dump(m, out / f"{asset_type}.joblib")
            metadata["models"][asset_type] = {"windows": len(feats), "threshold": round(m.threshold, 4)}
            print(f"{asset_type}: {len(feats)} ventanas, umbral={m.threshold:.4f}")

    # metadata.json: para saber con qué versión de scikit-learn se entrenó (si cambia, conviene reentrenar)
    with open(out / "metadata.json", "w", encoding="utf-8") as fh:
        json.dump(metadata, fh, indent=2)

    # comprobar que el backend podrá cargarlos
    return 0 if check_models(cfg, args.out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
