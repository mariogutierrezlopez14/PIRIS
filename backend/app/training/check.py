"""Carga y comprobación de los modelos de detección.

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


def load_models(models_dir, assets):
    """Un modelo por activo: <id>.joblib (T²+Q calibrado en ese activo) o, si no existe, <tipo>.joblib
    (Isolation Forest compartido por tipo). Si falta, error con el comando para entrenar."""
    meta_path = os.path.join(models_dir, "metadata.json")
    if os.path.exists(meta_path):
        meta = json.load(open(meta_path, encoding="utf-8"))
        if meta.get("sklearn_version") != sklearn.__version__:
            log.warning("Modelos entrenados con scikit-learn %s y cargados con %s: conviene reentrenar",
                        meta.get("sklearn_version"), sklearn.__version__)
    models, cache = {}, {}
    for a in assets:
        path = os.path.join(models_dir, f"{a['id']}.joblib")
        if not os.path.exists(path):
            path = os.path.join(models_dir, f"{a['type']}.joblib")
        if not os.path.exists(path):
            raise FileNotFoundError(f"No hay modelo para {a['id']} en {models_dir}. Entrena los modelos con: {TRAIN_CMD}")
        if path not in cache:
            cache[path] = joblib.load(path)
        models[a["id"]] = cache[path]
    return models


def check_models(cfg, models_dir):
    """Comprueba que el modelo de cada activo carga y tiene las mismas variables que la configuración."""
    try:
        models = load_models(models_dir, cfg["assets"])
    except FileNotFoundError as exc:
        print(exc)
        return False
    ok = True
    for a in cfg["assets"]:
        variables, m = [s["variable"] for s in a["sensors"]], models[a["id"]]
        if m.variables != variables:
            print(f"{a['id']}: el modelo tiene {m.variables} y la configuración {variables}. Reentrena.")
            ok = False
        else:
            print(f"{a['id']}: modelo {type(m).__name__} OK ({len(variables)} variables, umbral {m.threshold:.4f})")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/plant_config.yaml")
    ap.add_argument("--models", default="models")
    args = ap.parse_args()
    cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
    raise SystemExit(0 if check_models(cfg, args.models) else 1)
