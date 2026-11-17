"""Tests del entrenamiento (M3): CSV del simulador -> modelos + metadata.json -> el backend los carga."""
import json
import os
import sys

import pytest
import yaml

from app.training import train
from app.training.check import check_models, load_models

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
CONFIG = os.path.join(ROOT, "config", "plant_config.yaml")
CFG = yaml.safe_load(open(CONFIG, encoding="utf-8"))

sys.path.insert(0, os.path.join(ROOT, "simulator"))
from sim.model import PlantModel  # noqa: E402


@pytest.fixture(scope="module")
def normal_csv(tmp_path_factory):
    """10 min de datos normales del simulador (como sim.generate)."""
    path = tmp_path_factory.mktemp("data") / "normal.csv"
    model = PlantModel(CFG, seed=1)
    ids = list(model.sensors)
    lines = ["t," + ",".join(ids)]
    for _ in range(600):
        t = model.t
        row = model.step()
        lines.append(",".join([str(t)] + [str(row[s]) for s in ids]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_train_creates_models_and_metadata(normal_csv, tmp_path):
    out = tmp_path / "models"
    assert train.main(["--config", CONFIG, "--data", str(normal_csv), "--out", str(out)]) == 0
    meta = json.loads((out / "metadata.json").read_text(encoding="utf-8"))
    # 600 filas -> (600-30)/5+1 = 115 ventanas por activo; las 3 CNC comparten modelo
    assert meta["models"]["PUMP"]["windows"] == 115 and meta["models"]["CNC"]["windows"] == 345
    models = load_models(out, ["PUMP", "CNC"])
    assert models["CNC"].variables == ["coolant_temp", "spindle_temp", "spindle_vib", "spindle_current"]
    assert check_models(CFG, out)


def test_missing_model_says_how_to_train(tmp_path):
    with pytest.raises(FileNotFoundError, match="trainer"):
        load_models(tmp_path, ["PUMP"])


def test_csv_without_all_sensors_is_rejected(normal_csv, tmp_path):
    bad = tmp_path / "bad.csv"
    lines = normal_csv.read_text(encoding="utf-8").splitlines()
    bad.write_text("\n".join(",".join(line.split(",")[:-1]) for line in lines), encoding="utf-8")
    assert train.main(["--config", CONFIG, "--data", str(bad), "--out", str(tmp_path / "m")]) == 1
