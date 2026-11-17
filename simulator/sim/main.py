"""Simulador PIRIS: publica telemetría por MQTT (1 Hz) y obedece comandos en `sim/control`.

Topics publicados:
  plant/<area>/<asset_id>/<variable>   payload: TelemetryMessage (JSON)
  sim/status (retained)                payload: {"online": true, "active_faults": [...], "t": ...}
Topic escuchado:
  sim/control   {"action": "inject", "scenario": "...", "asset_id": "...", "sensor_id": null, "ramp_s": 240}
                {"action": "repair", "asset_id": "..."}      {"action": "reset"}
"""
from __future__ import annotations

import json
import logging
import os
import queue
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from sim.model import PlantModel, load_config

log = logging.getLogger("simulator")
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
CONFIG_PATH = os.getenv("PLANT_CONFIG", "config/plant_config.yaml")


def telemetry_messages(model, values, areas, ts):
    """Lista de (topic, payload) de un paso. Los sensores sin valor (COMM_LOSS) no publican."""
    msgs = []
    for sensor_id, value in values.items():
        if value is None:
            continue
        asset_id, s = model.sensors[sensor_id]
        payload = {"asset_id": asset_id, "sensor_id": sensor_id, "variable": s["variable"],
                   "ts": ts, "value": value, "unit": s["unit"]}
        msgs.append((f"plant/{areas[asset_id]}/{asset_id}/{s['variable']}", payload))
    return msgs


def status_payload(model):
    faults = [{"scenario": f.scenario, "asset_id": f.asset_id, "sensor_id": f.sensor_id,
               "severity": round(f.severity(model.t), 2)} for f in model.faults]
    return {"online": True, "t": model.t, "active_faults": faults}


def apply_command(model, cmd):
    """Aplica un comando de sim/control. Lanza KeyError o ValueError si no es válido."""
    if cmd["action"] == "inject":
        if cmd["asset_id"] not in model.assets:
            raise ValueError(f"Activo desconocido: {cmd['asset_id']}")
        sensor_id = cmd.get("sensor_id")
        if sensor_id is not None and model.sensors.get(sensor_id, (None,))[0] != cmd["asset_id"]:
            raise ValueError(f"El sensor {sensor_id} no es de {cmd['asset_id']}")
        model.inject(cmd["scenario"], cmd["asset_id"], sensor_id, float(cmd.get("ramp_s", 240)))
    elif cmd["action"] == "repair":
        if cmd["asset_id"] not in model.assets:
            raise ValueError(f"Activo desconocido: {cmd['asset_id']}")
        model.repair(cmd["asset_id"])
    elif cmd["action"] == "reset":
        model.reset()
    else:
        raise ValueError(f"Acción desconocida: {cmd['action']}")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(CONFIG_PATH)
    model = PlantModel(cfg, seed=int(os.getenv("SIM_SEED", "7")))
    areas = {a["id"]: a["area"] for a in cfg["assets"]}
    commands: queue.Queue = queue.Queue()      # los callbacks MQTT corren en otro hilo -> cola

    def on_connect(client, userdata, flags, reason_code, properties):
        log.info("Conectado a MQTT (%s)", reason_code)
        client.subscribe("sim/control", qos=1)

    def on_message(client, userdata, msg):
        try:
            commands.put(json.loads(msg.payload))
        except json.JSONDecodeError:
            log.warning("Comando no válido: %r", msg.payload)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="piris-simulator")
    client.on_connect, client.on_message = on_connect, on_message
    client.will_set("sim/status", json.dumps({"online": False}), qos=1, retain=True)   # LWT
    # al arrancar con docker compose el broker puede no estar listo todavía: reintentar
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as exc:
            log.warning("No se puede conectar a MQTT (%s), reintento en 3 s", exc)
            time.sleep(3)
    client.loop_start()

    next_tick = time.monotonic()
    while True:
        status_changed = False
        while not commands.empty():
            cmd = commands.get()
            try:
                apply_command(model, cmd)
                log.info("Comando aplicado: %s", cmd)
                status_changed = True
            except (KeyError, ValueError) as exc:
                log.warning("Comando rechazado %s: %s", cmd, exc)

        ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        for topic, payload in telemetry_messages(model, model.step(), areas, ts):
            client.publish(topic, json.dumps(payload), qos=0)

        if status_changed or int(model.t) % 10 == 0:
            client.publish("sim/status", json.dumps(status_payload(model)), qos=1, retain=True)

        next_tick += 1.0
        time.sleep(max(0.0, next_tick - time.monotonic()))


if __name__ == "__main__":
    main()
