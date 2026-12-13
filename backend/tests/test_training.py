"""Tests del entrenamiento: CSV del simulador -> modelos + metadata.json -> el backend los carga."""
import json
import os
import sys

import pytest
import yaml

from app.detection import T2QModel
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
    last = {sid: s["nominal"] for sid, (_, s) in model.sensors.items()}
    lines = ["t," + ",".join(ids)]
    for _ in range(600):
        t = model.t
        last.update({s: v for s, v in model.step().items() if v is not None})   # mensaje perdido: último valor
        lines.append(",".join([str(t)] + [str(last[s]) for s in ids]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_train_by_default_creates_one_t2q_model_per_asset(normal_csv, tmp_path):
    out = tmp_path / "models"
    out.mkdir()
    (out / "PUMP.joblib").write_text("modelo viejo")           # se borra: no se mezclan tipos de modelo
    assert train.main(["--config", CONFIG, "--data", str(normal_csv), "--out", str(out)]) == 0
    assert sorted(p.name for p in out.glob("*.joblib")) == ["CNC-01.joblib", "CNC-02.joblib", "CNC-03.joblib",
                                                             "P-01.joblib"]
    models = load_models(out, CFG["assets"])
    assert isinstance(models["P-01"], T2QModel) and models["CNC-01"] is not models["CNC-02"]
    assert json.loads((out / "metadata.json").read_text(encoding="utf-8"))["model"] == "t2q"
    assert check_models(CFG, out)


def test_train_iforest_creates_one_model_per_type(normal_csv, tmp_path):
    out = tmp_path / "models"
    assert train.main(["--config", CONFIG, "--data", str(normal_csv), "--out", str(out), "--model", "iforest"]) == 0
    meta = json.loads((out / "metadata.json").read_text(encoding="utf-8"))
    # 600 filas -> (600-30)/5+1 = 115 ventanas por activo; las 3 CNC comparten modelo
    assert meta["models"]["PUMP"]["windows"] == 115 and meta["models"]["CNC"]["windows"] == 345
    models = load_models(out, CFG["assets"])
    assert models["CNC-02"].variables == ["coolant_temp", "spindle_temp", "spindle_vib", "spindle_current"]
    assert models["CNC-01"] is models["CNC-03"]                 # sin modelo propio, el de su tipo
    assert check_models(CFG, out)


def test_missing_model_says_how_to_train(tmp_path):
    with pytest.raises(FileNotFoundError, match="trainer"):
        load_models(tmp_path, CFG["assets"][:1])


def test_csv_without_all_sensors_is_rejected(normal_csv, tmp_path):
    bad = tmp_path / "bad.csv"
    lines = normal_csv.read_text(encoding="utf-8").splitlines()
    bad.write_text("\n".join(",".join(line.split(",")[:-1]) for line in lines), encoding="utf-8")
    assert train.main(["--config", CONFIG, "--data", str(bad), "--out", str(tmp_path / "m")]) == 1
