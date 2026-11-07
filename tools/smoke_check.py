"""Comprobación rápida de integración (regla 4 del §1 y checklist de A7).

Uso (con la demo arrancada):  python tools/smoke_check.py [http://localhost:8000]
Sale con código 1 si algo falla. No modifica nada: solo hace GET.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/") + "/api/v1"
failures = 0


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as r:
        return json.loads(r.read())


def check(name, fn):
    global failures
    try:
        detail = fn()
        print(f"  OK   {name}" + (f" — {detail}" if detail else ""))
    except Exception as exc:                    # noqa: BLE001 — queremos ver cualquier fallo
        failures += 1
        print(f"  FAIL {name} — {exc}")


def layout():
    d = get("/plant/layout")
    n = sum(len(a["sensors"]) for a in d["assets"])
    assert len(d["assets"]) == 4 and n == 17, f"{len(d['assets'])} activos, {n} sensores"
    return "4 activos, 17 sensores"


def live_values():
    s = get("/assets/state")["sensors"]
    missing = [k for k, v in s.items() if v["value"] is None]
    assert not missing, f"sin valor: {missing}"
    return "17 sensores con valor"


def telemetry_rows():
    a = get("/assets/P-01/telemetry?variable=flow&minutes=1&bucket_s=1")
    time.sleep(3)
    b = get("/assets/P-01/telemetry?variable=flow&minutes=1&bucket_s=1")
    assert b and (len(b) > len(a) or b[-1]["bucket"] != a[-1]["bucket"]), "TimescaleDB no recibe datos"
    return f"{len(b)} buckets en el último minuto"


def asset_detail():
    d = get("/assets/P-01")
    assert d["config"]["downstream"] == ["CNC-01", "CNC-02", "CNC-03"]
    return f"estado {d['state']}, {len(d['alerts'])} alertas abiertas, {len(d['work_orders'])} OT"


def scenarios():
    d = get("/simulation/scenarios")
    assert len(d["scenarios"]) == 9, len(d["scenarios"])
    return "9 escenarios"


print(f"PIRIS smoke check contra {BASE}")
for name, fn in [("layout", layout), ("valores en vivo", live_values), ("histórico en BD", telemetry_rows),
                 ("ficha del activo", asset_detail), ("catálogo de simulación", scenarios),
                 ("ejecuciones de simulación", lambda: f"{len(get('/simulation/runs'))} registradas")]:
    check(name, fn)
print("Todo correcto" if not failures else f"{failures} comprobación(es) fallida(s)")
sys.exit(1 if failures else 0)
