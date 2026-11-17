"""Mide los requisitos no funcionales para el documento (tarea M5) y escribe docs/nfr_medidos.md.

Uso (desde la raíz del repo):
    python tools/measure_nfr.py                               # medidas offline (usa replay.py)
    python tools/measure_nfr.py --live http://localhost:8000  # + latencia en vivo (con la demo arrancada)
"""
import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import replay  # noqa: E402
from replay import ASSETS, CFG, G, KB, SCENARIOS, TM, TYPES, Pipeline, check_criteria, run_scenario  # noqa: E402

from app.diagnosis import Diagnoser  # noqa: E402
from app.quality import SensorQuality  # noqa: E402
from app.scoring import priority  # noqa: E402


def time_it(fn, n):
    """Tiempo medio de fn() en milisegundos."""
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    return 1000 * (time.perf_counter() - t0) / n


def offline():
    r = {}
    t0 = time.perf_counter()
    models = replay.train_models()
    r["train_s"] = time.perf_counter() - t0

    fp = Pipeline(models, seed=99)
    for _ in range(3600):
        fp.tick()
    r["fp_alerts"] = len(fp.first_alert)

    runs = []
    for name, sc, asset, sensor, ramp in SCENARIOS:
        p = run_scenario(models, name, sc, asset, sensor, ramp, dur=300 if ramp == 0 else 420,
                         repair_at=200 if ramp == 0 else None, quiet=True)
        runs.append((sc, asset, sensor, p))
    r["criteria"] = check_criteria(fp, runs)

    # tiempos por escenario (segundos desde la inyección)
    r["mech"], r["sensor"] = [], []
    for sc, asset, sensor, p in runs:
        rel = lambda t: None if t is None else t - p.t0                    # noqa: E731
        if sensor is None and sc != "COMM_LOSS":
            fa = rel(p.first_alert.get(asset))
            d = p.first_diag.get((asset, sc))
            limit = rel(p.hi_zero.get(asset))
            r["mech"].append((sc, fa, rel(d[0]) if d else None, rel(p.first_state.get((asset, "CRITICAL"))),
                              limit, None if limit is None or fa is None else limit - fa))
        else:
            det = p.first_state.get((asset, "OFFLINE")) if sc == "COMM_LOSS" else p.first_fault.get(sensor)
            r["sensor"].append((sc, rel(det), len(p.first_alert)))

    # coste de cómputo de cada paso
    pump = ASSETS["P-01"]
    q = SensorQuality("P-01-flow", pump["sensors"][0])
    vals = iter(120 + np.random.default_rng(0).normal(0, 1.5, 200000))
    k = [0]

    def ingest():
        k[0] += 1
        q.on_value(k[0], next(vals))
    r["ingest_us"] = 1000 * time_it(ingest, 100000)

    det = fp.det["P-01"]
    window = {s["variable"]: s["nominal"] + np.random.default_rng(1).normal(0, s["noise_sd"], 30) for s in pump["sensors"]}
    r["eval_ms"] = time_it(lambda: det.evaluate(0, window, False), 300)
    dg = Diagnoser("PUMP", TYPES["PUMP"], KB)
    r["diag_ms"] = time_it(lambda: dg.diagnose({"flow": "LOW", "pressure": "LOW", "vibration": "HIGH",
                                                "bearing_temp": "NORMAL", "current": "NORMAL"}), 300)
    r["prio_us"] = 1000 * time_it(lambda: priority(8, 4, 4, "P-01", G, 0.6, CFG["priority_thresholds"]), 2000)
    return r


def live(base, seconds=30):
    """Latencia sensor -> pantalla: compara el ts del simulador con la hora a la que llega por el WebSocket."""
    from websockets.sync.client import connect
    lat, seen = [], set()
    with connect(base.replace("http", "ws") + "/ws") as ws:
        end = time.time() + seconds
        while time.time() < end:
            ev = json.loads(ws.recv(timeout=5))
            now = datetime.now(timezone.utc)
            if ev["type"] != "telemetry":
                continue
            for sid, s in ev["sensors"].items():
                if s["ts"] and (sid, s["ts"]) not in seen:
                    seen.add((sid, s["ts"]))
                    lat.append((now - datetime.fromisoformat(s["ts"])).total_seconds())
    rest = []
    for _ in range(50):
        t0 = time.perf_counter()
        urllib.request.urlopen(base + "/api/v1/assets/state", timeout=5).read()
        rest.append(1000 * (time.perf_counter() - t0))
    return {"p50": np.percentile(lat, 50), "p95": np.percentile(lat, 95), "max": max(lat),
            "rate": len(seen) / seconds, "rest_p50": np.percentile(rest, 50), "rest_p95": np.percentile(rest, 95)}


def report(r, lv):
    s = lambda v: "—" if v is None else f"{v:.0f} s"                     # noqa: E731
    ok = sum(1 for c in r["criteria"] if c[2])
    L = ["# PIRIS demo — Requisitos no funcionales medidos", "",
         f"Generado con `python tools/measure_nfr.py` el {datetime.now():%Y-%m-%d}. Los tiempos de detección se miden "
         "en tiempo simulado con `tools/replay.py` (mismo código que el backend, rampa de 240 s, evaluación cada 5 s); "
         "los costes de cómputo son tiempos reales en un portátil.", "",
         f"Criterios del §10 cumplidos: **{ok}/{len(r['criteria'])}**. "
         f"Falsas alarmas en 60 min normales: **{r['fp_alerts']}**.", "",
         "## Detección, diagnóstico y predicción", "",
         "| Escenario | Primera alerta | Diagnóstico correcto | CRITICAL | Límite de alarma | Antelación |",
         "|---|---|---|---|---|---|"]
    for sc, fa, d, crit, limit, lead in r["mech"]:
        L.append(f"| {sc} | {s(fa)} | {s(d)} | {s(crit)} | {s(limit)} | {s(lead)} |")
    L += ["", "Objetivos: primera alerta ≤ 60 s; diagnóstico ≤ 60 s después de la alerta. Antelación = tiempo entre la "
          "alerta y el momento en que se alcanzaría el límite de alarma.", "",
          "| Fallo de instrumentación | Detección (objetivo ≤ 10 s) | Alertas mecánicas |", "|---|---|---|"]
    for sc, det, n in r["sensor"]:
        L.append(f"| {sc} | {s(det)} | {n} |")
    L += ["", "## Rendimiento", "", "| Paso | Tiempo medio |", "|---|---|",
          f"| Calidad de dato por mensaje | {r['ingest_us']:.1f} µs |",
          f"| Evaluación de un activo (Isolation Forest + HI + ETA) | {r['eval_ms']:.1f} ms |",
          f"| Diagnóstico (red bayesiana) | {r['diag_ms']:.2f} ms |",
          f"| Prioridad | {r['prio_us']:.1f} µs |",
          f"| Entrenamiento (60 min simulados + 2 modelos) | {r['train_s']:.1f} s |", "",
          f"El ciclo de evaluación de los 4 activos cuesta unos {4 * r['eval_ms']:.0f} ms y se ejecuta cada "
          f"{TM['eval_period_s']} s, así que hay margen de sobra.", "", "## En vivo", ""]
    if lv:
        L += ["| Medida | Valor |", "|---|---|",
              f"| Latencia sensor → pantalla (p50 / p95 / máx.), objetivo ≤ 2 s | {lv['p50']:.2f} / {lv['p95']:.2f} / {lv['max']:.2f} s |",
              f"| Valores nuevos recibidos por segundo (deberían ser 17) | {lv['rate']:.1f} |",
              f"| `GET /assets/state` (p50 / p95) | {lv['rest_p50']:.0f} / {lv['rest_p95']:.0f} ms |"]
    else:
        L.append("_Pendiente: ejecutar `python tools/measure_nfr.py --live http://localhost:8000` con la demo arrancada._")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", help="URL del backend, p. ej. http://localhost:8000")
    ap.add_argument("--out", default=os.path.join(replay.ROOT, "docs", "nfr_medidos.md"))
    args = ap.parse_args()
    r = offline()
    lv = live(args.live) if args.live else None
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(report(r, lv))
    print(f"Tabla escrita en {args.out}")
