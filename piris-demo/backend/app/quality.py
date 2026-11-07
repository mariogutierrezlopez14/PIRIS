"""Calidad de dato por sensor (FR 5.1 / FR 5.2). Se ejecuta en la ingesta, ANTES de la detección."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

STUCK_N = 10            # 10 valores idénticos seguidos -> congelado
ERRATIC_N = 3           # 3 saltos > max_step ...
ERRATIC_WINDOW_S = 30   # ... en 30 s -> errático
RECOVERY_S = 30         # 30 s sin incidencias -> el sensor vuelve a OK


@dataclass
class SensorQuality:
    sensor_id: str
    cfg: dict
    status: str = "OK"                 # OK | SUSPECT | OFFLINE
    fault_code: str | None = None      # SENSOR_OUT_OF_RANGE | SENSOR_STUCK | SENSOR_ERRATIC | COMM_LOSS
    last_seen: float | None = None
    last_value: float | None = None
    last_fault_t: float = -1e9
    recent: deque = field(default_factory=lambda: deque(maxlen=STUCK_N))
    jumps: deque = field(default_factory=deque)

    def on_value(self, t: float, v: float) -> list[tuple[str, str | None]]:
        """Procesa una lectura. Devuelve eventos [(tipo, código)]: ("FAULT", code) | ("RESTORED", None)."""
        events = []
        if self.status == "OFFLINE":
            self.status, self.fault_code = "OK", None
            events.append(("RESTORED", "COMM_LOSS"))
        self.last_seen = t
        code = None
        c = self.cfg
        if not (c["phys_min"] <= v <= c["phys_max"]):
            code = "SENSOR_OUT_OF_RANGE"
        else:
            self.recent.append(v)
            if len(self.recent) == STUCK_N and len(set(self.recent)) == 1:
                code = "SENSOR_STUCK"
            if self.last_value is not None and abs(v - self.last_value) > c["max_step"]:
                self.jumps.append(t)
            while self.jumps and self.jumps[0] < t - ERRATIC_WINDOW_S:
                self.jumps.popleft()
            if len(self.jumps) >= ERRATIC_N:
                code = code or "SENSOR_ERRATIC"
            self.last_value = v
        if code:
            self.last_fault_t = t
            if self.status != "SUSPECT" or self.fault_code != code:
                events.append(("FAULT", code))
            self.status, self.fault_code = "SUSPECT", code
        elif self.status == "SUSPECT" and t - self.last_fault_t >= RECOVERY_S:
            events.append(("RESTORED", self.fault_code))
            self.status, self.fault_code = "OK", None
        return events

    def check_timeout(self, now: float, timeout_s: float) -> list[tuple[str, str | None]]:
        if self.status != "OFFLINE" and self.last_seen is not None and now - self.last_seen > timeout_s:
            self.status, self.fault_code = "OFFLINE", "COMM_LOSS"
            return [("FAULT", "COMM_LOSS")]
        return []
