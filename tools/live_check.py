"""Prueba en vivo de los 9 escenarios contra la demo arrancada (tareas M1, M2 y M4).

Uso:  python tools/live_check.py                     (todos, ~25 min con rampa de 240 s)
      python tools/live_check.py --ramp 120          (más corto)
      python tools/live_check.py COMM_LOSS SENSOR_STUCK

1. Escucha MQTT 10 s: 17 topics a ~1 Hz con el payload del §6.1 y sim/status con online=true.
2. Para cada escenario: reset, espera a que la planta esté sana, inyecta por la API y mide:
   - mecánicos: primera alerta (≤ 60 s con rampa 240), diagnóstico correcto y previsión (ETA).
   - sensor/comunicación: detección ≤ 10 s y ninguna alerta mecánica; después repara y espera la recuperación.
"""
import argparse
import json
import sys
import time
import urllib.request

import paho.mqtt.client as mqtt

API = "http://localhost:8000/api/v1"
SCENARIOS = [
    ("PUMP_IMPELLER_WEAR", "P-01", None), ("PUMP_BEARING_WEAR", "P-01", None),
    ("PUMP_FILTER_CLOGGING", "P-01", None), ("CNC_TOOL_WEAR", "CNC-02", None),
    ("CNC_SPINDLE_BEARING", "CNC-03", None), ("SENSOR_STUCK", "P-01", "P-01-pressure"),
    ("SENSOR_OUT_OF_RANGE", "CNC-01", "CNC-01-spindle_temp"), ("SENSOR_ERRATIC", "P-01", "P-01-flow"),
    ("COMM_LOSS", "CNC-03", None),
]
results = []


def get(path):
    return json.loads(urllib.request.urlopen(API + path, timeout=5).read())


def post(path, body=None):
    req = urllib.request.Request(API + path, data=json.dumps(body or {}).encode(), method="POST",
                                 headers={"X-Role": "MANAGER", "Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=5).read()


def check(name, ok, detail):
    results.append((name, ok))
    print(f"  {'OK   ' if ok else 'FALLO'} {name}: {detail}", flush=True)


def mechanical_alert(asset):
    try:
        return next((a for a in get("/alerts?status=open") if a["asset_id"] == asset and a["category"] == "MECHANICAL"), None)
    except Exception:
        return None


def asset_state(asset):
    return next(a for a in get("/assets/state")["assets"] if a["asset_id"] == asset)


def plant_healthy():
    st = get("/assets/state")
    return all(a["state"] == "HEALTHY" for a in st["assets"]) and all(s["status"] == "OK" for s in st["sensors"].values())


def wait_for(cond, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return time.time() - t0
        time.sleep(1)
    return None


def check_mqtt(host):
    counts, status, bad = {}, {}, []

    def on_message(client, userdata, msg):
        p = json.loads(msg.payload)
        if msg.topic == "sim/status":
            status.update(p)
            return
        counts[msg.topic] = counts.get(msg.topic, 0) + 1
        if set(p) != {"asset_id", "sensor_id", "variable", "ts", "value", "unit"} \
                or not msg.topic.endswith(f"/{p['asset_id']}/{p['variable']}"):
            bad.append(msg.topic)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_message = on_message
    client.connect(host, 1883)
    client.subscribe([("plant/#", 0), ("sim/status", 1)])
    client.loop_start()
    time.sleep(10)
    client.loop_stop()
    check("MQTT: 17 topics", len(counts) == 17, f"{len(counts)} topics")
    check("MQTT: ~1 mensaje/s por sensor", all(8 <= n <= 12 for n in counts.values()),
          f"{min(counts.values(), default=0)}-{max(counts.values(), default=0)} mensajes en 10 s")
    check("MQTT: payload §6.1", not bad, f"{len(bad)} incorrectos")
    check("MQTT: sim/status", status.get("online") is True, status)


def run(scenario, asset, sensor, ramp):
    print(f"\n== {scenario} ({sensor or asset})", flush=True)
    post("/simulation/reset")
    if wait_for(plant_healthy, 300) is None:
        check(f"{scenario}: planta sana antes de empezar", False, "no vuelve a HEALTHY en 300 s")
        return
    post("/simulation/inject", {"scenario": scenario, "asset_id": asset, "sensor_id": sensor, "ramp_s": ramp})
    t0 = time.time()

    if sensor is None and scenario != "COMM_LOSS":
        fa = wait_for(lambda: mechanical_alert(asset), ramp + 60)
        check(f"{scenario}: primera alerta", fa is not None and (ramp != 240 or fa <= 60), f"{fa and round(fa)} s")
        ok = lambda: ((mechanical_alert(asset) or {}).get("diagnosis") or {}).get("failure_mode") == scenario  # noqa: E731
        d = wait_for(ok, 90)
        check(f"{scenario}: diagnóstico correcto", d is not None, f"{round(time.time() - t0)} s" if d is not None else "no")
        eta = wait_for(lambda: asset_state(asset)["evaluation"]["eta_s"] is not None, 90)
        check(f"{scenario}: previsión (ETA)", eta is not None, asset_state(asset)["evaluation"]["eta_variable"])
        post(f"/simulation/repair/{asset}")
    else:
        if scenario == "COMM_LOSS":
            detected = lambda: asset_state(asset)["state"] == "OFFLINE"                  # noqa: E731
        else:
            detected = lambda: get("/assets/state")["sensors"][sensor]["status"] != "OK"  # noqa: E731
        det = wait_for(detected, 30)
        check(f"{scenario}: detectado", det is not None and det <= 11, f"{det and round(det)} s")
        time.sleep(30)                                          # que dé tiempo a que saliera una alerta mecánica
        check(f"{scenario}: sin alerta mecánica", mechanical_alert(asset) is None, "")
        post(f"/simulation/repair/{asset}")
        rec = wait_for(lambda: all(s["status"] == "OK" for k, s in get("/assets/state")["sensors"].items()
                                   if k.startswith(asset + "-")), 90)
        check(f"{scenario}: se recupera al reparar", rec is not None, f"{rec and round(rec)} s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("scenarios", nargs="*")
    ap.add_argument("--ramp", type=int, default=240)
    ap.add_argument("--mqtt-host", default="localhost")
    args = ap.parse_args()

    check_mqtt(args.mqtt_host)
    for sc, asset, sensor in SCENARIOS:
        if not args.scenarios or sc in args.scenarios:
            run(sc, asset, sensor, args.ramp)
    post("/simulation/reset")

    fails = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(fails)}/{len(results)} comprobaciones correctas")
    sys.exit(1 if fails else 0)
