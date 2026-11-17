"""Carga y comprobación de los modelos de detección (tarea M3).

Uso: python -m app.training.check --config config/plant_config.yaml --models models
"""
from __future__ import annotations

import argparse
import json
import logging
import os

import joblib
import sklearn
import yaml

log = logging.getLogger("piris")

TRAIN_CMD = "docker compose --profile train run --rm trainer"


def load_models(models_dir, asset_types):
    """Carga un modelo por tipo de activo. Si falta alguno, error con el comando para entrenar."""
    meta_path = os.path.join(models_dir, "metadata.json")
    if os.path.exists(meta_path):
        meta = json.load(open(meta_path, encoding="utf-8"))
        if meta.get("sklearn_version") != sklearn.__version__:
            log.warning("Modelos entrenados con scikit-learn %s y cargados con %s: conviene reentrenar",
                        meta.get("sklearn_version"), sklearn.__version__)
    models = {}
    for t in asset_types:
        path = os.path.join(models_dir, f"{t}.joblib")
        if not os.path.exists(path):
            raise FileNotFoundError(f"No existe {path}. Entrena los modelos con: {TRAIN_CMD}")
        models[t] = joblib.load(path)
    return models


def check_models(cfg, models_dir):
    """Comprueba que cada modelo carga y tiene las mismas variables que la configuración."""
    types = {a["type"]: [s["variable"] for s in a["sensors"]] for a in cfg["assets"]}
    try:
        models = load_models(models_dir, types)
    except FileNotFoundError as exc:
        print(exc)
        return False
    ok = True
    for t, variables in types.items():
        if models[t].variables != variables:
            print(f"{t}: el modelo tiene {models[t].variables} y la configuración {variables}. Reentrena.")
            ok = False
        else:
            print(f"{t}: modelo OK ({len(variables)} variables, umbral {models[t].threshold:.4f})")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/plant_config.yaml")
    ap.add_argument("--models", default="models")
    args = ap.parse_args()
    cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
    raise SystemExit(0 if check_models(cfg, args.models) else 1)
