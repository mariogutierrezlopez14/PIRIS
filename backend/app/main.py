"""Backend PIRIS: MQTT -> gemelo -> evaluación -> alertas/OT -> WebSocket/REST + persistencia.

Arranque: uvicorn app.main:app --host 0.0.0.0 --port 8000
Los módulos de alertas (alerts.py) y órdenes de trabajo (workorders.py) se enganchan en los puntos marcados con HOOK.
Las rutas REST están en app/api/ (assets.py, simulation.py; alerts/work-orders las añade Carlos).

Base de datos: si DATABASE_URL está definida, el backend se conecta (con reintentos), aplica el seed y
persiste telemetría y estados. Si no lo está (desarrollo rápido sin BD), arranca igualmente y las rutas
que necesitan la BD responden 503.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import asdict

import aiomqtt
import yaml
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from app.alerts import AlertManager
from app.api import alerts as alerts_api
from app.api import assets as assets_api
from app.api import simulation as simulation_api
from app.api import workorders as workorders_api
from app.db import Database
from app.scoring import build_graph
from app.seed import upsert_config
from app.simulation import SimulationTracker, build_catalog
from app.twin import PlantTwin
from app.workorders import WorkOrderManager

log = logging.getLogger("piris")
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
CONFIG_PATH = os.getenv("PLANT_CONFIG", "config/plant_config.yaml")
KB_PATH = os.getenv("KNOWLEDGE_BASE", "config/knowledge_base.yaml")
MODELS_DIR = os.getenv("MODELS_DIR", "models")
DATABASE_URL = os.getenv("DATABASE_URL")


class WSHub:
    """Difunde eventos JSON a todos los navegadores conectados y a los listeners internos (p. ej. KPIs)."""
    def __init__(self):
        self.clients: set[WebSocket] = set()
        self.listeners: list = []                 # async def listener(event: dict)

    async def broadcast(self, event: dict):
        data = json.dumps(event, default=str)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                self.clients.discard(ws)
        for listener in self.listeners:
            try:
                await listener(event)
            except Exception:
                log.exception("Error en listener de eventos")


async def mqtt_loop(app: FastAPI):
    twin, hub, db = app.state.twin, app.state.hub, app.state.db
    while True:                                           # reconexión automática
        try:
            async with aiomqtt.Client(MQTT_HOST, MQTT_PORT, identifier="piris-backend") as client:
                app.state.mqtt = client
                await client.subscribe("plant/#")
                await client.subscribe("sim/status")
                log.info("Suscrito a plant/# y sim/status")
                async for message in client.messages:
                    try:
                        payload = json.loads(message.payload)
                    except json.JSONDecodeError:
                        log.warning("Payload no JSON en %s", message.topic)
                        continue
                    if message.topic.matches("sim/status"):
                        app.state.sim_status = payload
                        await hub.broadcast({"type": "sim_status", **payload})
                        continue
                    if db is not None:
                        db.add_telemetry(payload)          # se guarda todo, también lo no fiable (§8.9)
                    for ev in twin.on_measurement(payload):
                        await hub.broadcast({"type": "sensor_quality", **ev})
                        await app.state.alerts.on_quality_event(ev)
        except aiomqtt.MqttError as exc:
            app.state.mqtt = None
            log.warning("MQTT desconectado (%s); reintento en 3 s", exc)
            await asyncio.sleep(3)


async def periodic_loop(app: FastAPI):
    twin, hub, db, tracker = app.state.twin, app.state.hub, app.state.db, app.state.sim_tracker
    tm = twin.tm
    tick = 0
    while True:
        await asyncio.sleep(1)
        tick += 1
        try:
            for ev in twin.check_timeouts():
                await hub.broadcast({"type": "sensor_quality", **ev})
                await app.state.alerts.on_quality_event(ev)
            if db is not None:
                await db.flush_telemetry()
            snap = twin.snapshot()
            await hub.broadcast({"type": "telemetry", "sensors": snap["sensors"]})
            if tick % tm["eval_period_s"] == 0:
                evaluations = [twin.evaluate(aid) for aid in twin.assets]
                for ev in evaluations:
                    await app.state.alerts.on_evaluation(ev)
                    await app.state.workorders.on_evaluation(ev)
                    await tracker.on_evaluation(ev)           # KPI alarm_limit_at (§8.10)
                if db is not None:
                    await db.log_states(twin.pop_state_changes())
                else:
                    twin.pop_state_changes()
                await hub.broadcast({"type": "asset_state",
                                     "assets": [{"asset_id": e.asset_id, "state": twin.state[e.asset_id], **asdict(e)}
                                                for e in evaluations]})
        except Exception:
            log.exception("Error en el ciclo periódico (se continúa)")   # un fallo puntual no detiene la planta


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    with open(KB_PATH, encoding="utf-8") as f:
        kb = yaml.safe_load(f)
    app.state.cfg, app.state.kb = cfg, kb
    app.state.twin, app.state.hub = PlantTwin(cfg, MODELS_DIR), WSHub()
    app.state.mqtt, app.state.sim_status = None, {}

    app.state.db = None
    if DATABASE_URL:
        db = Database(DATABASE_URL)
        await db.connect()
        await upsert_config(db.pool, cfg, kb)
        app.state.db = db
    else:
        log.warning("DATABASE_URL no definida: el backend arranca SIN persistencia")

    app.state.sim_catalog = build_catalog(cfg, kb)
    app.state.sim_tracker = SimulationTracker(app.state.db, app.state.hub, app.state.sim_catalog)
    app.state.hub.listeners.append(app.state.sim_tracker.on_event)
    app.state.alerts = AlertManager(app.state.db, app.state.hub, app.state.twin, kb, build_graph(cfg))
    await app.state.alerts.load_open()
    app.state.workorders = WorkOrderManager(app.state.db, app.state.hub, app.state.twin, app.state.alerts, kb)
    await app.state.workorders.load_verifying()

    tasks = [asyncio.create_task(mqtt_loop(app)), asyncio.create_task(periodic_loop(app))]
    yield
    for t in tasks:
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await t
    if app.state.db is not None:
        await app.state.db.flush_telemetry()
        await app.state.db.close()


app = FastAPI(title="PIRIS demo API", lifespan=lifespan)
app.include_router(assets_api.router)
app.include_router(simulation_api.router)
app.include_router(alerts_api.router)
app.include_router(workorders_api.router)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    app.state.hub.clients.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "snapshot", **app.state.twin.snapshot()}, default=str))
        if app.state.sim_status:
            await ws.send_text(json.dumps({"type": "sim_status", **app.state.sim_status}, default=str))
        while True:
            await ws.receive_text()          # el cliente no necesita enviar nada; mantiene viva la conexión
    except WebSocketDisconnect:
        app.state.hub.clients.discard(ws)