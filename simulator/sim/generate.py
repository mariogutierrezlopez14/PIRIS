"""Genera datos de operación NORMAL (sin MQTT, sin esperar) para entrenar los modelos.

Uso: python -m sim.generate --seconds 3600 --seed 1 --out data/normal.csv
Un mensaje perdido se guarda como el último valor recibido.
"""
from __future__ import annotations

import argparse
import csv
import os

from sim.model import PlantModel, load_config


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/plant_config.yaml")
    ap.add_argument("--seconds", type=int, default=3600)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="data/normal.csv")
    args = ap.parse_args()

    model = PlantModel(load_config(args.config), seed=args.seed)
    sensor_ids = list(model.sensors)
    last = {sid: s["nominal"] for sid, (_, s) in model.sensors.items()}   # por si se pierde el primero
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["t", *sensor_ids])
        for _ in range(args.seconds):
            t = model.t
            last.update({s: v for s, v in model.step().items() if v is not None})
            w.writerow([t, *[last[s] for s in sensor_ids]])
    print(f"{args.seconds} filas x {len(sensor_ids)} sensores -> {args.out}")


if __name__ == "__main__":
    main()
