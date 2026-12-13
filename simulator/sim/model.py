"""Modelo de planta del simulador PIRIS (1 paso = 1 segundo).

- Cada sensor = valor nominal + efectos de fallo + acoplamientos + ruido gaussiano.
- Acoplamiento bomba -> CNC: menos caudal => sube la temperatura del refrigerante (con inercia térmica).
- Los fallos mecánicos tienen una severidad s(t) que crece de 0 a 1 en `ramp_s` segundos.
- Los fallos de sensor/comunicación alteran SOLO lo publicado, no el estado físico.
- Realismo (parámetros en la sección `realism` de la configuración):
    * diferencias entre unidades: el nominal real de cada sensor se desvía hasta ±unit_offset. Depende de
      `unit_seed`, no de la semilla de la ejecución: es la misma planta en todas las ejecuciones.
    * imperfecciones de medida: resolución del sensor (cuantización), picos aislados y mensajes perdidos.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

import yaml

# Efectos de cada modo de fallo mecánico: variable -> (tipo, k)
#   "mul": valor * (1 + k*s)     "add": valor + k*s
MECHANICAL_SCENARIOS: dict[str, dict] = {
    "PUMP_IMPELLER_WEAR":   {"asset_type": "PUMP", "effects": {"flow": ("mul", -0.50), "pressure": ("mul", -0.45),
                                                               "vibration": ("add", 5.5), "bearing_temp": ("add", 2.0)}},
    "PUMP_BEARING_WEAR":    {"asset_type": "PUMP", "effects": {"vibration": ("add", 6.0), "bearing_temp": ("add", 35.0),
                                                               "current": ("mul", 0.08)}},
    "PUMP_FILTER_CLOGGING": {"asset_type": "PUMP", "effects": {"flow": ("mul", -0.50), "pressure": ("mul", -0.35),
                                                               "vibration": ("add", 0.4), "current": ("mul", -0.15)}},
    "CNC_TOOL_WEAR":        {"asset_type": "CNC", "effects": {"spindle_current": ("mul", 0.40), "spindle_vib": ("add", 3.5),
                                                              "spindle_temp": ("add", 12.0)}},
    "CNC_SPINDLE_BEARING":  {"asset_type": "CNC", "effects": {"spindle_vib": ("add", 4.0), "spindle_temp": ("add", 20.0)}},
}
SENSOR_SCENARIOS = {"SENSOR_STUCK", "SENSOR_OUT_OF_RANGE", "SENSOR_ERRATIC", "COMM_LOSS"}

COOLANT_GAIN = 20.0      # °C extra por unidad de caudal perdido (1 - Q/Qnom)
THERMAL_TAU_S = 20.0     # constante de tiempo de la temperatura del refrigerante
SPINDLE_COUPLING = 0.9   # °C de husillo por °C de refrigerante
LOAD_AMPL_A = 0.6        # ciclo de mecanizado en la corriente del husillo
LOAD_PERIOD_S = 90.0


@dataclass
class ActiveFault:
    scenario: str
    asset_id: str
    sensor_id: str | None = None
    start_t: float = 0.0
    ramp_s: float = 240.0
    frozen_value: float | None = None

    def severity(self, t: float) -> float:
        return min(1.0, max(0.0, (t - self.start_t) / self.ramp_s)) if self.ramp_s > 0 else 1.0


@dataclass
class PlantModel:
    config: dict
    seed: int | None = None
    t: float = 0.0
    faults: list[ActiveFault] = field(default_factory=list)

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        self.assets = {a["id"]: a for a in self.config["assets"]}
        self.sensors = {}  # sensor_id -> (asset_id, sensor_cfg)
        for a in self.config["assets"]:
            for s in a["sensors"]:
                self.sensors[f'{a["id"]}-{s["variable"]}'] = (a["id"], s)
        self.coolant_temp = {aid: 22.0 for aid, a in self.assets.items() if a["type"] == "CNC"}
        self.supplier = {d["target"]: d["source"] for d in self.config["dependencies"]}
        self.real = self.config["realism"]
        urng = random.Random(self.real["unit_seed"])            # nominal real / nominal de la configuración
        self.unit = {sid: 1 + urng.uniform(-self.real["unit_offset"], self.real["unit_offset"]) for sid in self.sensors}

    # ---------- control ----------
    def inject(self, scenario: str, asset_id: str, sensor_id: str | None = None, ramp_s: float = 240.0):
        if scenario in MECHANICAL_SCENARIOS:
            if MECHANICAL_SCENARIOS[scenario]["asset_type"] != self.assets[asset_id]["type"]:
                raise ValueError(f"{scenario} no aplica a {asset_id}")
            self.faults = [f for f in self.faults if not (f.asset_id == asset_id and f.scenario in MECHANICAL_SCENARIOS)]
        elif scenario not in SENSOR_SCENARIOS:
            raise ValueError(f"Escenario desconocido: {scenario}")
        self.faults.append(ActiveFault(scenario, asset_id, sensor_id, self.t, ramp_s))

    def repair(self, asset_id: str):
        """Elimina TODOS los fallos del activo (mecánicos y de sensor)."""
        self.faults = [f for f in self.faults if f.asset_id != asset_id]

    def reset(self):
        self.faults = []

    # ---------- física ----------
    def _true_values(self) -> dict[str, float]:
        """Valores físicos reales (antes de fallos de sensor), sin ruido."""
        vals: dict[str, float] = {}
        # 1) nominales + fallos mecánicos
        for sid, (aid, s) in self.sensors.items():
            v = float(s["nominal"]) * self.unit[sid]
            for f in self.faults:
                if f.asset_id == aid and f.scenario in MECHANICAL_SCENARIOS:
                    kind, k = MECHANICAL_SCENARIOS[f.scenario]["effects"].get(s["variable"], (None, 0))
                    sev = f.severity(self.t)
                    if kind == "mul":
                        v *= 1 + k * sev
                    elif kind == "add":
                        v += k * sev
            vals[sid] = v
        # 2) acoplamiento bomba -> CNC con inercia térmica
        for cnc, temp in self.coolant_temp.items():
            pump = self.supplier[cnc]
            q_ratio = vals[f"{pump}-flow"] / (self.sensors[f"{pump}-flow"][1]["nominal"] * self.unit[f"{pump}-flow"])
            target = 22.0 + COOLANT_GAIN * max(0.0, 1.0 - q_ratio)
            temp += (target - temp) / THERMAL_TAU_S
            self.coolant_temp[cnc] = temp
            vals[f"{cnc}-coolant_temp"] += temp - 22.0
            vals[f"{cnc}-spindle_temp"] += SPINDLE_COUPLING * (temp - 22.0)
            vals[f"{cnc}-spindle_current"] += LOAD_AMPL_A * math.sin(2 * math.pi * self.t / LOAD_PERIOD_S)
        return vals

    def step(self) -> dict[str, float | None]:
        """Avanza 1 s y devuelve lo que publican los sensores (None = no publica)."""
        true_vals = self._true_values()
        out: dict[str, float | None] = {}
        for sid, (aid, s) in self.sensors.items():
            v = true_vals[sid] + self.rng.gauss(0.0, s["noise_sd"])
            for f in self.faults:
                hits = f.asset_id == aid and (f.sensor_id is None or f.sensor_id == sid)
                if not hits or f.scenario in MECHANICAL_SCENARIOS:
                    continue
                if f.scenario == "COMM_LOSS":
                    v = None
                elif f.scenario == "SENSOR_STUCK":
                    if f.frozen_value is None:
                        f.frozen_value = round(v, 3)
                    v = f.frozen_value
                elif f.scenario == "SENSOR_OUT_OF_RANGE":
                    v = s["phys_max"] * 1.5
                elif f.scenario == "SENSOR_ERRATIC" and self.rng.random() < 0.3:
                    v += self.rng.choice([-1, 1]) * 4 * s["max_step"]
            if v is not None:
                v = self._measure(v, s)
            out[sid] = None if v is None else round(v, 3)
        self.t += 1.0
        return out

    def _measure(self, v: float, s: dict) -> float | None:
        """Imperfecciones de medida: mensaje perdido, pico aislado y resolución del sensor."""
        r = self.real
        if self.rng.random() < r["drop_prob"]:
            return None
        if self.rng.random() < r["spike_prob"]:
            v += self.rng.choice([-1, 1]) * r["spike_size"] * s["max_step"]
        res = r["resolution"][s["variable"]]
        return round(v / res) * res


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)
