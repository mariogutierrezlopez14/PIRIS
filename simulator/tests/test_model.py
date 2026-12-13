"""Tests del simulador: escenarios de fallo, acoplamiento bomba -> CNC y contrato MQTT.
Ejecutar desde simulator/:  python -m pytest -q"""
import os
import statistics

import pytest

from sim.main import apply_command, status_payload, telemetry_messages
from sim.model import MECHANICAL_SCENARIOS, SENSOR_SCENARIOS, PlantModel, load_config

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
CFG = load_config(os.path.join(ROOT, "config", "plant_config.yaml"))
AREAS = {a["id"]: a["area"] for a in CFG["assets"]}
NOMINAL = {f'{a["id"]}-{s["variable"]}': s["nominal"] for a in CFG["assets"] for s in a["sensors"]}
SENSOR_CFG = {f'{a["id"]}-{s["variable"]}': s for a in CFG["assets"] for s in a["sensors"]}


def run(model, seconds):
    """Avanza `seconds` pasos y devuelve la lista de salidas."""
    return [model.step() for _ in range(seconds)]


def mean_of(rows, sid):
    vals = [r[sid] for r in rows if r[sid] is not None]
    return statistics.fmean(vals)


# ---------------- operación normal ----------------
def test_publishes_17_sensors_per_step():
    m = PlantModel(CFG, seed=1)
    out = m.step()
    assert len(out) == 17 and all(v is not None for v in out.values())
    assert m.t == 1.0


def test_normal_operation_stays_near_nominal_and_inside_limits():
    m = PlantModel(CFG, seed=1)
    rows = run(m, 600)
    for sid, cfg in SENSOR_CFG.items():
        mean = mean_of(rows, sid)
        tol = max(4 * cfg["noise_sd"], 0.7 if "current" in sid else 0)   # la corriente del husillo tiene ciclo ±0.6 A
        assert abs(mean - cfg["nominal"] * m.unit[sid]) <= tol, (sid, mean)       # nominal real de esta unidad
        for r in rows:
            if r[sid] is None:                                   # mensaje perdido
                continue
            assert cfg["phys_min"] <= r[sid] <= cfg["phys_max"]
            if cfg["alarm_high"] is not None:
                assert r[sid] < cfg["alarm_high"], (sid, r[sid])
            if cfg["alarm_low"] is not None:
                assert r[sid] > cfg["alarm_low"], (sid, r[sid])


def test_same_seed_is_deterministic():
    a, b = run(PlantModel(CFG, seed=5), 50), run(PlantModel(CFG, seed=5), 50)
    assert a == b


def test_spindle_current_has_machining_cycle():
    m = PlantModel(CFG, seed=1)
    rows = run(m, 900)                               # 10 ciclos de 90 s
    # máximo cerca de t=22 s (sin(2π·t/90)=1) y mínimo cerca de t=67 s de cada ciclo
    hi = mean_of([r for t, r in enumerate(rows) if 18 <= t % 90 < 27], "CNC-01-spindle_current")
    lo = mean_of([r for t, r in enumerate(rows) if 63 <= t % 90 < 72], "CNC-01-spindle_current")
    assert hi - lo == pytest.approx(1.2, abs=0.4)


# ---------------- fallos mecánicos ----------------
@pytest.mark.parametrize("scenario,asset", [
    ("PUMP_IMPELLER_WEAR", "P-01"), ("PUMP_BEARING_WEAR", "P-01"), ("PUMP_FILTER_CLOGGING", "P-01"),
    ("CNC_TOOL_WEAR", "CNC-02"), ("CNC_SPINDLE_BEARING", "CNC-03")])
def test_mechanical_effects_at_full_severity(scenario, asset):
    m = PlantModel(CFG, seed=3)
    m.inject(scenario, asset, ramp_s=10)
    rows = run(m, 200)[-60:]                     # severidad 1 y refrigerante estabilizado
    for var, (kind, k) in MECHANICAL_SCENARIOS[scenario]["effects"].items():
        sid = f"{asset}-{var}"
        nom = NOMINAL[sid]
        expected = nom * (1 + k) if kind == "mul" else nom + k   # en CNC no hay acoplamiento: la bomba está sana
        assert mean_of(rows, sid) == pytest.approx(expected, abs=max(0.05 * abs(expected), 3 * SENSOR_CFG[sid]["noise_sd"])), sid


def test_severity_ramps_linearly():
    m = PlantModel(CFG, seed=1)
    m.inject("PUMP_BEARING_WEAR", "P-01", ramp_s=100)
    f = m.faults[0]
    assert f.severity(m.t) == 0 and f.severity(m.t + 50) == pytest.approx(0.5) and f.severity(m.t + 500) == 1


def test_pump_flow_loss_heats_cnc_coolant_with_inertia():
    m = PlantModel(CFG, seed=2)
    m.inject("PUMP_IMPELLER_WEAR", "P-01", ramp_s=1)
    rows = run(m, 200)
    # objetivo = nominal de la unidad + 20·(1 − 0.5) = +10 °C; con τ = 20 s, a los 20 s va por ~63 %
    base = 22 * m.unit["CNC-01-coolant_temp"]
    early = mean_of(rows[15:25], "CNC-01-coolant_temp") - base
    late = mean_of(rows[-30:], "CNC-01-coolant_temp") - base
    assert 4 < early < 8
    assert late == pytest.approx(10, abs=0.5)
    # el husillo suma 0.9 × (T_ref − 22)
    assert mean_of(rows[-30:], "CNC-01-spindle_temp") == pytest.approx(35 * m.unit["CNC-01-spindle_temp"] + 0.9 * 10,
                                                                         abs=0.6)


def test_bearing_wear_does_not_cascade():
    m = PlantModel(CFG, seed=2)
    m.inject("PUMP_BEARING_WEAR", "P-01", ramp_s=1)
    rows = run(m, 120)
    assert mean_of(rows[-30:], "CNC-02-coolant_temp") == pytest.approx(22, abs=0.2)


def test_new_mechanical_fault_replaces_previous_on_same_asset():
    m = PlantModel(CFG, seed=1)
    m.inject("PUMP_IMPELLER_WEAR", "P-01")
    m.inject("PUMP_BEARING_WEAR", "P-01")
    assert [f.scenario for f in m.faults] == ["PUMP_BEARING_WEAR"]


def test_mechanical_scenario_on_wrong_asset_type_is_rejected():
    with pytest.raises(ValueError):
        PlantModel(CFG).inject("CNC_TOOL_WEAR", "P-01")
    with pytest.raises(ValueError):
        PlantModel(CFG).inject("NOT_A_SCENARIO", "P-01")


# ---------------- fallos de sensor y comunicación ----------------
def test_sensor_stuck_freezes_only_that_sensor():
    m = PlantModel(CFG, seed=1)
    m.inject("SENSOR_STUCK", "P-01", "P-01-pressure", 0)
    rows = run(m, 20)
    assert len({r["P-01-pressure"] for r in rows} - {None}) == 1
    assert len({r["P-01-flow"] for r in rows}) > 1


def test_sensor_out_of_range_publishes_1_5_times_phys_max():
    m = PlantModel(CFG, seed=1)
    m.inject("SENSOR_OUT_OF_RANGE", "CNC-01", "CNC-01-spindle_temp", 0)
    assert m.step()["CNC-01-spindle_temp"] == pytest.approx(150 * 1.5)


def test_sensor_erratic_produces_jumps_above_max_step():
    m = PlantModel(CFG, seed=1)
    m.inject("SENSOR_ERRATIC", "P-01", "P-01-flow", 0)
    rows = run(m, 100)
    flows = [r["P-01-flow"] for r in rows if r["P-01-flow"] is not None]
    jumps = sum(1 for a, b in zip(flows, flows[1:]) if abs(b - a) > 15)
    assert jumps >= 20                               # p = 0.3 por muestra, cada pico da hasta 2 saltos


def test_comm_loss_whole_asset_and_single_sensor():
    m = PlantModel(CFG, seed=1)
    m.inject("COMM_LOSS", "CNC-03", None, 0)
    m.inject("COMM_LOSS", "P-01", "P-01-current", 0)
    out = m.step()
    assert all(out[f"CNC-03-{v}"] is None for v in ("coolant_temp", "spindle_temp", "spindle_vib", "spindle_current"))
    assert out["P-01-current"] is None and out["P-01-flow"] is not None and out["CNC-02-spindle_vib"] is not None


def test_sensor_faults_do_not_change_physics():
    a, b = PlantModel(CFG, seed=4), PlantModel(CFG, seed=4)
    b.inject("SENSOR_OUT_OF_RANGE", "P-01", "P-01-flow", 0)
    ra, rb = run(a, 30), run(b, 30)
    assert [r["CNC-01-coolant_temp"] for r in ra] == [r["CNC-01-coolant_temp"] for r in rb]


# ---------------- repair / reset ----------------
def test_repair_removes_all_faults_of_the_asset_only():
    m = PlantModel(CFG, seed=1)
    m.inject("PUMP_IMPELLER_WEAR", "P-01")
    m.inject("SENSOR_STUCK", "P-01", "P-01-pressure", 0)
    m.inject("COMM_LOSS", "CNC-03", None, 0)
    m.repair("P-01")
    assert [(f.scenario, f.asset_id) for f in m.faults] == [("COMM_LOSS", "CNC-03")]
    m.reset()
    assert m.faults == []


def test_stuck_sensor_unfreezes_after_repair():
    m = PlantModel(CFG, seed=1)
    m.inject("SENSOR_STUCK", "P-01", "P-01-pressure", 0)
    run(m, 5)
    m.repair("P-01")
    assert len({r["P-01-pressure"] for r in run(m, 10)}) > 1


# ---------------- contrato MQTT y comandos ----------------
def test_topics_and_payloads_follow_contract():
    m = PlantModel(CFG, seed=1)
    msgs = telemetry_messages(m, m.step(), AREAS, "2026-11-20T10:00:00.000+00:00")
    assert len(msgs) == 17
    topic, payload = next((t, p) for t, p in msgs if p["sensor_id"] == "P-01-flow")
    assert topic == "plant/cooling/P-01/flow"
    assert set(payload) == {"asset_id", "sensor_id", "variable", "ts", "value", "unit"}
    assert payload["unit"] == "l/min" and isinstance(payload["value"], float)
    assert all(t.startswith("plant/machining/CNC-") for t, p in msgs if p["asset_id"].startswith("CNC"))
    assert all(p["sensor_id"] == f'{p["asset_id"]}-{p["variable"]}' for _, p in msgs)


def test_comm_loss_sensors_are_not_published():
    m = PlantModel(CFG, seed=1)
    m.inject("COMM_LOSS", "CNC-03", None, 0)
    msgs = telemetry_messages(m, m.step(), AREAS, "ts")
    assert len(msgs) == 13 and not any(p["asset_id"] == "CNC-03" for _, p in msgs)


def test_status_payload_lists_active_faults_with_severity():
    m = PlantModel(CFG, seed=1)
    apply_command(m, {"action": "inject", "scenario": "PUMP_IMPELLER_WEAR", "asset_id": "P-01",
                      "sensor_id": None, "ramp_s": 100})
    run(m, 50)
    st = status_payload(m)
    assert st["online"] is True and st["t"] == 50.0
    assert st["active_faults"] == [{"scenario": "PUMP_IMPELLER_WEAR", "asset_id": "P-01",
                                    "sensor_id": None, "severity": 0.5}]


@pytest.mark.parametrize("cmd", [
    {"action": "inject", "scenario": "SENSOR_STUCK", "asset_id": "P-01", "sensor_id": "CNC-01-spindle_vib"},
    {"action": "inject", "scenario": "SENSOR_STUCK", "asset_id": "P-01", "sensor_id": "P-01-nope"},
    {"action": "inject", "scenario": "PUMP_IMPELLER_WEAR", "asset_id": "P-99"},
    {"action": "repair", "asset_id": "P-99"},
    {"action": "explode"},
    {"scenario": "PUMP_IMPELLER_WEAR"},
])
def test_invalid_commands_are_rejected(cmd):
    with pytest.raises((KeyError, ValueError)):
        apply_command(PlantModel(CFG), cmd)


def test_all_nine_scenarios_are_accepted_by_apply_command():
    targets = {"PUMP_IMPELLER_WEAR": ("P-01", None), "PUMP_BEARING_WEAR": ("P-01", None),
               "PUMP_FILTER_CLOGGING": ("P-01", None), "CNC_TOOL_WEAR": ("CNC-02", None),
               "CNC_SPINDLE_BEARING": ("CNC-03", None), "SENSOR_STUCK": ("CNC-02", "CNC-02-spindle_vib"),
               "SENSOR_OUT_OF_RANGE": ("P-01", "P-01-flow"), "SENSOR_ERRATIC": ("P-01", "P-01-flow"),
               "COMM_LOSS": ("CNC-03", None)}
    assert set(targets) == set(MECHANICAL_SCENARIOS) | SENSOR_SCENARIOS
    m = PlantModel(CFG, seed=1)
    for sc, (asset, sensor) in targets.items():
        apply_command(m, {"action": "inject", "scenario": sc, "asset_id": asset, "sensor_id": sensor, "ramp_s": 60})
    m.step()
    apply_command(m, {"action": "reset"})
    assert m.faults == []


# ---------------- realismo: diferencias entre unidades e imperfecciones de medida ----------------
def test_unit_offsets_belong_to_the_plant_not_to_the_run():
    a, b = PlantModel(CFG, seed=1), PlantModel(CFG, seed=2)
    assert a.unit == b.unit                                       # misma planta con otra semilla de ruido
    off = CFG["realism"]["unit_offset"]
    assert all(1 - off <= u <= 1 + off for u in a.unit.values())
    assert a.unit["CNC-01-spindle_temp"] != a.unit["CNC-02-spindle_temp"]    # cada unidad es distinta
    rows = run(a, 600)
    assert mean_of(rows, "CNC-01-spindle_temp") == pytest.approx(35 * a.unit["CNC-01-spindle_temp"], abs=0.1)


def test_measurements_are_quantized_and_some_are_lost():
    m = PlantModel(CFG, seed=3)
    rows = run(m, 2000)
    res = CFG["realism"]["resolution"]["flow"]
    flows = [r["P-01-flow"] for r in rows if r["P-01-flow"] is not None]
    assert all(abs(v / res - round(v / res)) < 1e-6 for v in flows)
    lost = sum(v is None for r in rows for v in r.values())
    assert 0 < lost < 3 * CFG["realism"]["drop_prob"] * 2000 * len(rows[0])


def test_simulation_is_deterministic_with_seed():
    assert run(PlantModel(CFG, seed=4), 50) == run(PlantModel(CFG, seed=4), 50)
