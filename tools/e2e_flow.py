"""Recorrido de extremo a extremo del guion de la demo contra el backend en vivo (http://localhost:8000).

Registra por WebSocket los eventos alert / work_order / sim_run y comprueba el criterio 6.
Uso (con la demo arrancada y sin fallos activos): python tools/e2e_flow.py
"""
import asyncio
import json
import sys
import time
import urllib.request

import websockets

BASE = "http://localhost:8000/api/v1"
T0 = time.monotonic()
EVENTS = []


def t():
    return f"t={time.monotonic() - T0:6.1f}s"


def call(method, path, body=None, role="MANAGER", tech=None):
    h = {"Content-Type": "application/json", "X-Role": role}
    if tech:
        h["X-Technician-Id"] = tech
    req = urllib.request.Request(BASE + path, method=method, headers=h,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or "null")


async def listen():
    async with websockets.connect("ws://localhost:8000/ws", max_size=None) as ws:
        async for raw in ws:
            m = json.loads(raw)
            if m["type"] == "alert":
                a = m["alert"]
                key = (m["action"], a["id"], a["status"], a["priority"], a.get("failure_mode"), a.get("parent_alert_id"))
                if not EVENTS or EVENTS[-1][1] != key:
                    dg = a.get("diagnosis") or {}
                    print(f"{t()} WS alert {m['action']:8} #{a['id']} {a['asset_id']:6} {a['category']:13} {a['status']:11} "
                          f"{a['priority']:8} {a.get('failure_mode')} conf={dg.get('confidence')} parent={a.get('parent_alert_id')}")
                EVENTS.append((time.monotonic() - T0, key))
            elif m["type"] == "work_order":
                w = m["work_order"]
                print(f"{t()} WS work_order {m['action']:9} #{w['id']} {w['status']} verif={w.get('verification')}")
            elif m["type"] == "sim_run":
                r = m["run"]
                print(f"{t()} WS sim_run #{r['id']} latency={r['detection_latency_s']} lead={r['lead_time_s']} "
                      f"diag={r['diagnosed_mode']} ok={r['diagnosis_correct']}")


async def wait_for(pred, timeout, label):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        await asyncio.sleep(1)
    print(f"{t()} !!! TIMEOUT esperando: {label}")
    return None


def open_alert(asset, category="MECHANICAL"):
    _, alerts = call("GET", "/alerts?status=open")
    return next((a for a in alerts if a["asset_id"] == asset and a["category"] == category
                 and a["parent_alert_id"] is None), None)


def wo_status(wo_id):
    _, wos = call("GET", "/work-orders")
    return next((w for w in wos if w["id"] == wo_id), {}).get("status")


async def main():
    delay = float(sys.argv[sys.argv.index("--complete-delay") + 1]) if "--complete-delay" in sys.argv else 5
    lt = asyncio.create_task(listen())
    await asyncio.sleep(1)
    print(f"{t()} >>> inject PUMP_IMPELLER_WEAR P-01 ramp 120:",
          call("POST", "/simulation/inject", {"scenario": "PUMP_IMPELLER_WEAR", "asset_id": "P-01", "ramp_s": 120})[0])
    alert = await wait_for(lambda: (a := open_alert("P-01")) and a["diagnosis"].get("identified") and a, 120,
                           "alerta P-01 identificada")
    await asyncio.sleep(25)                                   # dejar que aparezcan las secundarias
    _, alerts = call("GET", "/alerts?status=open")
    print(f"{t()} alertas abiertas: {[(a['id'], a['asset_id'], a['priority'], a['parent_alert_id']) for a in alerts]}")

    st, wo = call("POST", "/work-orders", {"alert_id": alert["id"], "technician_id": "T-01"})
    print(f"{t()} >>> crear OT -> {st} #{wo.get('id') if isinstance(wo, dict) else wo}")
    st2, _ = call("POST", "/work-orders", {"alert_id": alert["id"], "technician_id": "T-01"})
    print(f"{t()} >>> crear OT duplicada -> {st2} (esperado 409)")
    print(f"{t()} >>> start -> {call('POST', f'/work-orders/{wo['id']}/start', role='TECHNICIAN', tech='T-01')[0]}")
    await asyncio.sleep(10)
    t_c1 = time.monotonic()
    print(f"{t()} >>> complete SIN reparar -> "
          f"{call('POST', f'/work-orders/{wo['id']}/complete', {'actions': 'Revisión'}, role='TECHNICIAN', tech='T-01')[0]}")
    await wait_for(lambda: wo_status(wo["id"]) == "REOPENED", 90, "REOPENED")
    print(f"{t()} === reabierta {time.monotonic() - t_c1:.0f} s después de completar (esperado: ~25 s)")
    a = call("GET", f"/alerts/{alert['id']}")[1]
    print(f"{t()} alerta tras reapertura: status={a['status']} recurrent={a['recurrent']} (esperado: IN_PROGRESS, true)")

    print(f"{t()} >>> repair P-01 -> {call('POST', '/simulation/repair/P-01')[0]}")
    print(f"{t()} >>> start -> {call('POST', f'/work-orders/{wo['id']}/start', role='TECHNICIAN', tech='T-01')[0]}")
    await asyncio.sleep(delay)
    t_c2 = time.monotonic()
    print(f"{t()} >>> complete TRAS reparar -> "
          f"{call('POST', f'/work-orders/{wo['id']}/complete', {'actions': 'Sustitución del rodete'}, role='TECHNICIAN', tech='T-01')[0]}")
    res = await wait_for(lambda: (s := wo_status(wo["id"])) in ("CLOSED", "REOPENED") and s, 200, "CLOSED")
    print(f"{t()} === resultado {res} {time.monotonic() - t_c2:.0f} s después de completar (esperado: CLOSED a 120 s)")
    a = call("GET", f"/alerts/{alert['id']}")[1]
    print(f"{t()} alerta final: status={a['status']}; hijas={[ (c['id'], c['status']) for c in a['children']]}")
    print(f"{t()} runs: {call('GET', '/simulation/runs')[1][:1]}")
    lt.cancel()


asyncio.run(main())
