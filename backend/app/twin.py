"""Gemelo digital en memoria: último valor, calidad, ventanas, detectores y estado de cada activo."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone

import numpy as np

from app.detection import AssetDetector, AssetEvaluation
from app.quality import SensorQuality
from app.training.check import load_models


class PlantTwin:
    def __init__(self, cfg: dict, models_dir: str):
        self.cfg, self.tm = cfg, cfg["timing"]
        self.assets = {a["id"]: a for a in cfg["assets"]}
        self.variables = {aid: [s["variable"] for s in a["sensors"]] for aid, a in self.assets.items()}
        self.sensor_cfg = {f'{aid}-{s["variable"]}': s for aid, a in self.assets.items() for s in a["sensors"]}
        self.asset_of = {f'{aid}-{s["variable"]}': aid for aid, a in self.assets.items() for s in a["sensors"]}
        self.quality = {sid: SensorQuality(sid, s) for sid, s in self.sensor_cfg.items()}
        self.buffers = {sid: deque(maxlen=self.tm["window_s"]) for sid in self.sensor_cfg}
        self.latest: dict[str, dict] = {}                       # sensor_id -> {"value","ts"}
        models = load_models(models_dir, cfg["assets"])   # uno por activo (o por tipo); error claro si no hay
        self.detectors = {aid: AssetDetector(aid, {s["variable"]: s for s in a["sensors"]}, models[aid], self.tm)
                          for aid, a in self.assets.items()}
        self.state = {aid: "HEALTHY" for aid in self.assets}   # HEALTHY|WARNING|CRITICAL|OFFLINE|MAINTENANCE
        self.in_maintenance: set[str] = set()                   # lo gestiona el servicio de órdenes de trabajo
        self.last_eval: dict[str, AssetEvaluation] = {}
        self.state_changes: list[tuple] = []                    # (ts, asset_id, state, hi) -> asset_state_log

    def pop_state_changes(self) -> list[tuple]:
        """Cambios de estado pendientes de persistir en asset_state_log (los vacía)."""
        changes, self.state_changes = self.state_changes, []
        return changes

    # ---------- ingesta (cada mensaje MQTT) ----------
    def on_measurement(self, msg: dict) -> list[dict]:
        sid, v, now = msg["sensor_id"], float(msg["value"]), time.monotonic()
        if sid not in self.quality:
            return []
        self.latest[sid] = {"value": v, "ts": msg["ts"]}
        q = self.quality[sid]
        events = [{"sensor_id": sid, "asset_id": msg["asset_id"], "kind": k, "code": c, "value": v}
                  for k, c in q.on_value(now, v)]
        if any(e["kind"] == "FAULT" for e in events):
            self.buffers[sid].clear()     # los valores previos a detectar el fallo tampoco son fiables
        if q.status == "OK":
            self.buffers[sid].append(v)
        return events

    # ---------- watchdog (cada segundo) ----------
    def check_timeouts(self) -> list[dict]:
        now = time.monotonic()
        return [{"sensor_id": sid, "asset_id": self.asset_of[sid], "kind": k, "code": c, "value": None}
                for sid, q in self.quality.items() for k, c in q.check_timeout(now, self.tm["sensor_timeout_s"])]

    # ---------- evaluación (cada eval_period_s) ----------
    def evaluate(self, aid: str) -> AssetEvaluation:
        sids = [f"{aid}-{v}" for v in self.variables[aid]]
        statuses = [self.quality[s].status for s in sids]
        t = time.monotonic()
        if all(s == "OFFLINE" for s in statuses):
            ev = AssetEvaluation(aid, t, "OFFLINE", state="OFFLINE")
        else:
            if self.state[aid] == "OFFLINE":
                self.detectors[aid].reset()
            suspended = any(s != "OK" for s in statuses) or \
                any(len(self.buffers[s]) < self.tm["window_s"] // 2 for s in sids)
            window = {v: np.array(self.buffers[f"{aid}-{v}"]) for v in self.variables[aid]}
            ev = self.detectors[aid].evaluate(t, window, suspended)
            if ev.status == "SUSPENDED":           # sin evaluación: se mantiene el último estado de la máquina
                prev = self.state[aid]
                ev.state = prev if prev not in ("OFFLINE", "MAINTENANCE") else "HEALTHY"
        if aid in self.in_maintenance:
            ev.state = "MAINTENANCE"
        if ev.state != self.state[aid] or aid not in self.last_eval:   # 1.ª evaluación: estado inicial
            self.state_changes.append((datetime.now(timezone.utc), aid, ev.state,
                                       ev.hi if ev.status == "OK" else None))
        self.state[aid] = ev.state
        self.last_eval[aid] = ev
        return ev

    def restart_asset(self, aid: str):
        """Tras completar una OT: vacía ventanas y reinicia el detector (la verificación usa solo datos nuevos)."""
        for v in self.variables[aid]:
            self.buffers[f"{aid}-{v}"].clear()
        self.detectors[aid].reset()

    # ---------- vistas para la API ----------
    def layout(self) -> dict:
        return {"assets": [{k: a[k] for k in ("id", "name", "type", "area", "category", "criticality", "layout")}
                           | {"sensors": [{"id": f'{a["id"]}-{s["variable"]}', **s} for s in a["sensors"]]}
                           for a in self.cfg["assets"]],
                "dependencies": self.cfg["dependencies"],
                "scene": self.cfg.get("scene", {})}             # gemelo 3D: escala, cámara, zonas y capas

    def asset_config(self, aid: str) -> dict:
        a = self.assets[aid]
        return {k: a[k] for k in ("id", "name", "type", "area", "category", "criticality", "layout")} | {
            "sensors": [{"id": f"{aid}-{s['variable']}", **s} for s in a["sensors"]],
            "upstream": [d["source"] for d in self.cfg["dependencies"] if d["target"] == aid],
            "downstream": [d["target"] for d in self.cfg["dependencies"] if d["source"] == aid]}

    def asset_view(self, aid: str) -> dict:
        """Estado vivo de un activo: estado, última evaluación y último valor/calidad de cada sensor."""
        ev = self.last_eval.get(aid)
        sensors = {}
        for v in self.variables[aid]:
            sid, q = f"{aid}-{v}", self.quality[f"{aid}-{v}"]
            sensors[sid] = {**self.latest.get(sid, {"value": None, "ts": None}),
                            "status": q.status, "fault_code": q.fault_code}
        return {"state": self.state[aid], "in_maintenance": aid in self.in_maintenance,
                "evaluation": None if ev is None else asdict(ev), "sensors": sensors}

    def snapshot(self) -> dict:
        assets = []
        for aid in self.assets:
            ev = self.last_eval.get(aid)
            assets.append({"asset_id": aid, "state": self.state[aid],
                           "evaluation": None if ev is None else asdict(ev)})
        sensors = {sid: {**self.latest.get(sid, {"value": None, "ts": None}),
                         "status": q.status, "fault_code": q.fault_code}
                   for sid, q in self.quality.items()}
        return {"assets": assets, "sensors": sensors}
