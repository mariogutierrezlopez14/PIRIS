"""Detección (FR 2.1), indicador de salud y predicción (FR 2.3) por activo."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
from sklearn.ensemble import IsolationForest


# ---------------- utilidades de ingeniería ----------------
def deviation(value: float, cfg: dict) -> float:
    """Desviación normalizada con signo: 0 = nominal, +1 = límite de alarma alto, -1 = límite de alarma bajo."""
    nom = cfg["nominal"]
    if value >= nom:
        return 0.0 if cfg["alarm_high"] is None else (value - nom) / (cfg["alarm_high"] - nom)
    return 0.0 if cfg["alarm_low"] is None else -(nom - value) / (nom - cfg["alarm_low"])


def symptom(d: float, thr: float) -> str:
    return "HIGH" if d >= thr else "LOW" if d <= -thr else "NORMAL"


# ---------------- features + modelo ----------------
def window_features(window: dict[str, np.ndarray], variables: list[str]) -> np.ndarray:
    """Media de cada variable + desviación típica de las vibraciones en la ventana."""
    feats = [float(np.mean(window[v])) for v in variables]
    feats += [float(np.std(window[v])) for v in variables if "vib" in v]
    return np.array(feats)


@dataclass
class AssetTypeModel:
    variables: list[str]
    model: IsolationForest
    threshold: float          # score de anomalía por encima del cual una ventana es anómala

    def score(self, x: np.ndarray) -> float:
        return float(-self.model.score_samples(x.reshape(1, -1))[0])   # mayor = más anómalo


def train_model(X: np.ndarray, variables: list[str], quantile: float = 0.995, seed: int = 42) -> AssetTypeModel:
    model = IsolationForest(n_estimators=200, random_state=seed).fit(X)
    scores = -model.score_samples(X)
    return AssetTypeModel(variables, model, float(np.quantile(scores, quantile)))


# ---------------- evaluación periódica ----------------
@dataclass
class AssetEvaluation:
    asset_id: str
    t: float
    status: str                       # OK | SUSPENDED (datos no fiables) | OFFLINE
    anomaly_score: float | None = None
    raw_anomalous: bool = False
    confirmed: bool = False
    hi: float = 1.0
    deviations: dict = field(default_factory=dict)    # var -> {"value","d","symptom"}
    eta_s: float | None = None
    eta_variable: str | None = None
    state: str = "HEALTHY"


@dataclass
class AssetDetector:
    asset_id: str
    sensor_cfg: dict                  # variable -> cfg
    model: AssetTypeModel
    timing: dict
    consec_anom: int = 0
    consec_norm: int = 0
    confirmed: bool = False
    d_hist: dict = field(default_factory=dict)        # variable -> deque[(t, d)]

    def reset(self):
        """Arranque limpio (tras reparación o vuelta de OFFLINE)."""
        self.consec_anom = self.consec_norm = 0
        self.confirmed = False
        self.d_hist.clear()

    def evaluate(self, t: float, window: dict[str, np.ndarray], suspended: bool) -> AssetEvaluation:
        tm = self.timing
        ev = AssetEvaluation(self.asset_id, t, "OK")
        if suspended:
            # Algún sensor no es fiable: no se ejecuta el modelo (evita confundir fallo de sensor con fallo mecánico)
            ev.status = "SUSPENDED"
            ev.confirmed = self.confirmed
            return ev
        # 1) desviaciones de ingeniería, HI y síntomas
        for var, cfg in self.sensor_cfg.items():
            mean = float(np.mean(window[var]))
            d = deviation(mean, cfg)
            ev.deviations[var] = {"value": round(mean, 3), "d": round(d, 3),
                                  "symptom": symptom(d, tm["symptom_threshold"])}
            self.d_hist.setdefault(var, deque(maxlen=tm["trend_window_evals"])).append((t, d))
        max_dev = max(abs(x["d"]) for x in ev.deviations.values())
        ev.hi = round(max(0.0, 1.0 - min(1.0, max_dev)), 3)
        # 2) modelo estadístico + persistencia
        ev.anomaly_score = self.model.score(window_features(window, self.model.variables))
        ev.raw_anomalous = ev.anomaly_score > self.model.threshold and max_dev >= tm["min_deviation_gate"]
        if ev.raw_anomalous:
            self.consec_anom, self.consec_norm = self.consec_anom + 1, 0
        else:
            self.consec_norm, self.consec_anom = self.consec_norm + 1, 0
        if not self.confirmed and self.consec_anom >= tm["persistence_evals"]:
            self.confirmed = True
        elif self.confirmed and self.consec_norm >= tm["clear_evals"]:
            self.confirmed = False
        ev.confirmed = self.confirmed
        # 3) predicción: extrapolación lineal de |d| hasta 1 (límite de alarma)
        if self.confirmed:
            ev.eta_s, ev.eta_variable = self._predict(tm)
        # 4) estado de salud
        if ev.hi <= tm["hi_critical"] or (self.confirmed and ev.eta_s is not None and ev.eta_s <= tm["eta_critical_s"]):
            ev.state = "CRITICAL"      # HI bajo = límite de ingeniería casi alcanzado: crítico aunque no esté confirmado
        elif self.confirmed:
            ev.state = "WARNING"
        return ev

    def _predict(self, tm) -> tuple[float | None, str | None]:
        best = (None, None)
        for var, hist in self.d_hist.items():
            if len(hist) < tm["trend_window_evals"] // 2:
                continue
            ts = np.array([h[0] for h in hist])
            ds = np.abs(np.array([h[1] for h in hist]))
            if ds[-1] >= 1.0:
                return 0.0, var                      # ya ha cruzado el límite
            slope, intercept = np.polyfit(ts, ds, 1)
            if slope <= 1e-4 or ds[-1] < tm["min_deviation_gate"]:
                continue
            pred = slope * ts + intercept
            ss_res = float(np.sum((ds - pred) ** 2))
            ss_tot = float(np.sum((ds - ds.mean()) ** 2)) or 1e-12
            if 1 - ss_res / ss_tot < tm["trend_min_r2"]:
                continue
            eta = (1.0 - ds[-1]) / slope
            if best[0] is None or eta < best[0]:
                best = (float(eta), var)
        return best
