# PIRIS — Guía de implementación de la demo

**Para:** Alejandro, Clara, Mario y Carlos
**Duración:** 3 semanas (15 días laborables)
**Documento complementario:** `PIRIS_H3_cambios_documento.md`, con los cambios al documento H3 alineados con esta demo

Esta guía contiene todo lo necesario para construir la demo sin decisiones pendientes: arquitectura, contratos entre módulos, base de datos, algoritmos con sus parámetros, API, interfaz, reparto, calendario y guion de la presentación.

> **El núcleo ya está probado.** Simulador, calidad de dato, detección, predicción, diagnóstico y priorización se han ejecutado como prototipo. También se ha probado de extremo a extremo con un broker MQTT real: simulador → backend → WebSocket → navegador. Los resultados están en el §10. El código de referencia está en los **Anexos**: copiadlo en el repositorio tal cual y construid encima. Lo que queda por implementar (gestor de alertas, órdenes de trabajo, persistencia, pantallas) está especificado con pseudocódigo y contratos.

---

## 0. Qué demuestra la demo (y qué no)

**Objetivo:** ver funcionar el sistema completo en una planta pequeña.

1. **Estado en tiempo real:** plano 2D con los activos coloreados por estado y valores en vivo.
2. **Detección y predicción:** se inyecta una degradación y PIRIS la detecta antes de que se alcancen los límites de alarma, estimando cuánto tiempo falta.
3. **Causa y solución:** diagnóstico con probabilidad, alternativas y acción correctiva recomendada.
4. **Priorización y cascada:** la avería de la bomba prioriza su alerta y agrupa como secundarias las de las máquinas que dependen de ella.
5. **Fallo de sensor ≠ fallo de máquina:** un sensor congelado o sin comunicación genera una alerta de instrumentación, no una avería mecánica.
6. **Ciclo de mantenimiento:** alerta → orden de trabajo → intervención → verificación automática (falla si no se ha reparado; cierra si se ha reparado).

**Fuera de alcance** (es arquitectura objetivo, ver el documento de cambios, D1):
- Kafka, Flink, Redis y servidor BaSyx.
- Vista 3D, autenticación real y edición de configuración en caliente.
- Datos de planta real.

---

## 1. Reglas del equipo

1. **Los contratos de esta guía están congelados desde el día 1:** topics MQTT, payloads, API REST, eventos WebSocket y esquema SQL. Cambiarlos exige avisar a los cuatro y actualizar la guía.
2. **`main` siempre arranca.** Se trabaja en ramas `feat/<id>-<desc>` (por ejemplo `feat/K3-alert-manager`). Cada PR lo revisa otra persona.
3. **No se tocan parámetros de detección sin ejecutar `python tools/replay.py all`** y comprobar que siguen cumpliéndose los criterios del §10.
4. **Integración diaria:** al final de cada día, `docker compose up` con lo que haya en `main` y un vistazo al dashboard.
5. **Definición de «hecho»:** el código está en `main`, tiene tests si es lógica de backend, cumple el criterio de aceptación de su tarea (§12) y alguien más lo ha visto funcionar.

---

## 2. Arquitectura de la demo

```
┌──────────────┐  MQTT plant/<area>/<asset>/<variable>  ┌──────────────┐
│  Simulador   │ ─────────────────────────────────────▶ │  Mosquitto   │
│  (Python)    │ ◀───────── MQTT sim/control ────────── │   :1883      │
└──────────────┘ ─────────── MQTT sim/status ─────────▶ └──────┬───────┘
                                                               │ suscripción plant/#, sim/status
                                                        ┌──────▼──────────────────────────────────┐
                                                        │ Backend FastAPI (un proceso, asyncio)   │
                                                        │  ingesta → calidad de dato → gemelo     │
                                                        │  cada 5 s: detección + HI + predicción  │
                                                        │           → alertas (diagnóstico,       │
                                                        │             cascada, prioridad)         │
                                                        │           → órdenes de trabajo          │
                                                        │  REST /api/v1/...   WebSocket /ws       │
                                                        └──────┬───────────────────────┬──────────┘
                                                               │ asyncpg               │ HTTP + WS
                                                        ┌──────▼───────┐        ┌──────▼──────────┐
                                                        │ PostgreSQL + │        │ Frontend React  │
                                                        │ TimescaleDB  │        │ (Vite, :5173)   │
                                                        └──────────────┘        └─────────────────┘
```

**Contenedores:** `mosquitto`, `db`, `simulator` y `backend`. El frontend se ejecuta con `npm run dev`.

**Ritmos:**

| Proceso | Periodo | Qué hace |
|---|---|---|
| Simulador | 1 s | Publica 17 valores (uno por sensor) |
| Ingesta | por mensaje | Calidad de dato → ventana deslizante → último valor |
| Vigilancia | 1 s | Timeout de sensores; escritura por lotes en TimescaleDB; evento `telemetry` por WS |
| Evaluación | 5 s | Detección, HI, predicción y estado por activo → alertas → OT → evento `asset_state` por WS |

**Planta:**

```
                 ┌─────────┐
            ┌───▶│ CNC-01  │  criticidad 5
┌───────┐   │    └─────────┘
│ P-01  │───┼───▶│ CNC-02  │  criticidad 4
│ bomba │   │    └─────────┘
└───────┘   └───▶│ CNC-03  │  criticidad 3
criticidad 5     └─────────┘
```

---

## 3. Estructura del repositorio

```
piris-demo/
├── docker-compose.yml
├── config/
│   ├── plant_config.yaml        # activos, sensores, límites, dependencias, tiempos   (Anexo A)
│   ├── knowledge_base.yaml      # tabla FMEA, síntomas, acciones, técnicos             (Anexo A)
│   └── mosquitto.conf
├── db/init/001_schema.sql       # esquema completo                                     (Anexo B)
├── data/                        # normal.csv (generado, no se versiona)
├── models/                      # PUMP.joblib, CNC.joblib (generados, no se versionan)
├── simulator/
│   ├── Dockerfile, requirements.txt
│   └── sim/ model.py, main.py, generate.py                                            (Anexo D)
├── backend/
│   ├── Dockerfile, requirements.txt
│   ├── app/
│   │   ├── main.py              # FastAPI: lifespan, bucles, WS, rutas               (Anexo E, esqueleto)
│   │   ├── twin.py              # gemelo en memoria                                    (Anexo E)
│   │   ├── quality.py           # calidad de dato                                      (Anexo E)
│   │   ├── detection.py         # Isolation Forest, HI, predicción, estado             (Anexo E)
│   │   ├── diagnosis.py         # red bayesiana (pgmpy)                                (Anexo E)
│   │   ├── scoring.py           # grafo NetworkX + prioridad                           (Anexo E)
│   │   ├── alerts.py            # POR HACER (Carlos) — §8.7
│   │   ├── workorders.py        # POR HACER (Carlos) — §8.8
│   │   ├── db.py                # POR HACER (Alejandro) — §8.9
│   │   ├── seed.py              # POR HACER (Alejandro) — §8.9
│   │   ├── api/                 # POR HACER — rutas REST del §6.2
│   │   └── training/train.py                                                           (Anexo E)
│   └── tests/test_core.py       # 12 tests que pasan                                   (Anexo F)
├── tools/replay.py              # test de aceptación offline                           (Anexo F)
└── frontend/                    # Vite + React                                         (Anexo G, base)
    ├── package.json, vite.config.js, index.html
    └── src/ main.jsx, App.jsx, store.jsx, components/…
```

`.gitignore`: `data/`, `models/`, `node_modules/`, `__pycache__/`, `.venv/`.

---

## 4. Puesta en marcha

### 4.1 Con Docker (lo normal)

```bash
docker compose build

# 1) Generar datos normales y entrenar (la primera vez, o si cambia plant_config.yaml o el simulador)
docker compose run --rm simulator python -m sim.generate --config /app/config/plant_config.yaml \
       --seconds 3600 --seed 1 --out /app/data/normal.csv
docker compose run --rm backend python -m app.training.train --config /app/config/plant_config.yaml \
       --data /app/data/normal.csv --out /app/models
#   -> PUMP: 715 ventanas, umbral≈0.58 · CNC: 2145 ventanas, umbral≈0.60

# 2) Arrancar
docker compose up -d
curl localhost:8000/api/v1/assets/state      # valores en vivo a los ~15 s

# 3) Frontend
cd frontend && npm install && npm run dev    # http://localhost:5173
```

**Entrenad siempre dentro del contenedor del backend.** Así la versión de scikit-learn que crea el modelo es la misma que lo carga.

### 4.2 Sin Docker (desarrollo rápido de un módulo)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt -r simulator/requirements.txt
# broker: docker run -p 1883:1883 -v $PWD/config/mosquitto.conf:/mosquitto/config/mosquitto.conf eclipse-mosquitto:2.0.18
cd simulator && PLANT_CONFIG=../config/plant_config.yaml python -m sim.main          # terminal 1
cd backend && PLANT_CONFIG=../config/plant_config.yaml MODELS_DIR=../models uvicorn app.main:app --reload   # terminal 2
cd backend && python -m pytest -q                                                     # tests
python tools/replay.py all                                                            # aceptación offline (~1 min)
```

### 4.3 Comandos útiles

```bash
# inyectar un fallo sin interfaz
curl -X POST localhost:8000/api/v1/simulation/inject -H 'Content-Type: application/json' \
     -d '{"scenario":"PUMP_IMPELLER_WEAR","asset_id":"P-01","ramp_s":240}'
curl -X POST localhost:8000/api/v1/simulation/repair/P-01
# ver el tráfico MQTT
docker compose exec mosquitto mosquitto_sub -t 'plant/#' -v | head
# consultar la BD
docker compose exec db psql -U piris -c "SELECT sensor_id, count(*) FROM telemetry GROUP BY 1;"
```

---

## 5. Configuración

Los dos YAML completos están en el **Anexo A**. Son la única fuente de parámetros: no se escriben números mágicos en el código.

### 5.1 Sensores y límites

`d` es la desviación normalizada: `0` en el valor nominal, `+1` en la alarma alta y `−1` en la alarma baja.

| Activo | Variable | Unidad | Nominal | Ruido σ | Alarma baja | Alarma alta | Rango físico | Salto máx. |
|---|---|---|---|---|---|---|---|---|
| P-01 | flow | l/min | 120 | 1.5 | 80 | 150 | 0–300 | 15 |
| P-01 | pressure | bar | 4.0 | 0.05 | 2.8 | 5.5 | 0–16 | 0.6 |
| P-01 | vibration | mm/s | 2.0 | 0.15 | — | 7.1 | 0–50 | 1.5 |
| P-01 | bearing_temp | °C | 50 | 0.4 | — | 80 | −20–200 | 4 |
| P-01 | current | A | 15 | 0.2 | 10 | 19 | 0–100 | 2 |
| CNC-x | coolant_temp | °C | 22 | 0.2 | — | 30 | −10–120 | 2 |
| CNC-x | spindle_temp | °C | 35 | 0.3 | — | 55 | −10–150 | 3 |
| CNC-x | spindle_vib | mm/s | 1.5 | 0.1 | — | 4.5 | 0–50 | 1 |
| CNC-x | spindle_current | A | 20 | 0.4 | — | 28 | 0–100 | 4 |

La alarma de vibración de la bomba (7.1 mm/s) es el límite de las zonas C/D de ISO 20816-3 para máquinas del grupo 2 sobre apoyo flexible.

### 5.2 Parámetros temporales (`timing` en `plant_config.yaml`)

| Parámetro | Valor | Significado |
|---|---|---|
| `window_s` / `eval_period_s` | 30 / 5 | Ventana deslizante evaluada cada 5 s |
| `sensor_timeout_s` | 5 | Sin datos 5 s → sensor OFFLINE |
| `persistence_evals` / `clear_evals` | 3 / 6 | Confirmar anomalía / despejarla |
| `min_deviation_gate` | 0.05 | \|d\| mínimo para confirmar (evita falsas alarmas solo estadísticas) |
| `symptom_threshold` | 0.10 | \|d\| ≥ 0.10 → síntoma HIGH/LOW |
| `hi_critical` / `eta_critical_s` | 0.25 / 120 | Umbrales de CRITICAL |
| `trend_window_evals` / `trend_min_r2` | 18 (90 s) / 0.8 | Regresión para la predicción |
| `verification_window_s` | 120 | Ventana de verificación post-reparación |
| `priority_thresholds` | CRITICAL ≥ 150, WARNING ≥ 60 | Prioridad de alertas |

### 5.3 Base de conocimiento (tabla FMEA)

| Código | Tipo | Síntomas esperados (en el orden de las variables) | S | O | D | RPN | Especialidad |
|---|---|---|---|---|---|---|---|
| PUMP_IMPELLER_WEAR | PUMP | flow LOW, pressure LOW, vibration HIGH, temp NORMAL, current NORMAL | 8 | 4 | 4 | 128 | MECH |
| PUMP_BEARING_WEAR | PUMP | flow NORMAL, pressure NORMAL, vibration HIGH, temp HIGH, current HIGH | 7 | 5 | 3 | 105 | MECH |
| PUMP_FILTER_CLOGGING | PUMP | flow LOW, pressure LOW, vibration NORMAL, temp NORMAL, current LOW | 6 | 6 | 3 | 108 | FLUID |
| PUMP_UNKNOWN | PUMP | (uniforme) | 5 | 2 | 5 | 50 | MECH |
| CNC_TOOL_WEAR | CNC | coolant NORMAL, spindle_temp HIGH, vib HIGH, current HIGH | 6 | 6 | 3 | 108 | TOOL |
| CNC_SPINDLE_BEARING | CNC | coolant NORMAL, spindle_temp HIGH, vib HIGH, current NORMAL | 8 | 3 | 4 | 96 | MECH |
| CNC_INSUFFICIENT_COOLING | CNC | coolant HIGH, spindle_temp HIGH, vib NORMAL, current NORMAL | 5 | 4 | 3 | 60 | FLUID |
| CNC_UNKNOWN | CNC | (uniforme) | 5 | 2 | 5 | 50 | MECH |
| SENSOR_OUT_OF_RANGE / STUCK / ERRATIC | ANY | — | 4 | 4 | 2–3 | 32–48 | INSTR |
| COMM_LOSS | ANY | — | 5 | 3 | 2 | 30 | INSTR |

Los modos `*_UNKNOWN` y `CNC_INSUFFICIENT_COOLING` llevan `secondary_candidate: true`: pueden ser consecuencia de un fallo aguas arriba (§8.7).

---

## 6. Contratos

### 6.1 MQTT

| Topic | Dirección | QoS | Payload |
|---|---|---|---|
| `plant/<area>/<asset_id>/<variable>` (p. ej. `plant/cooling/P-01/flow`) | simulador → backend | 0 | `{"asset_id":"P-01","sensor_id":"P-01-flow","variable":"flow","ts":"2026-11-20T10:00:00.000+00:00","value":118.42,"unit":"l/min"}` |
| `sim/control` | backend → simulador | 1 | `{"action":"inject","scenario":"PUMP_IMPELLER_WEAR","asset_id":"P-01","sensor_id":null,"ramp_s":240}` · `{"action":"repair","asset_id":"P-01"}` · `{"action":"reset"}` |
| `sim/status` (retained, LWT) | simulador → backend | 1 | `{"online":true,"t":120.0,"active_faults":[{"scenario":"...","asset_id":"P-01","sensor_id":null,"severity":0.42}]}` |

`area` vale `cooling` para P-01 y `machining` para las CNC. `sensor_id` sigue siempre el formato `<asset_id>-<variable>`.

### 6.2 API REST (`/api/v1`)

| Método y ruta | Rol | Respuesta / efecto | Responsable | Estado |
|---|---|---|---|---|
| `GET /plant/layout` | todos | activos, sensores (con límites) y dependencias | Alejandro | ✅ esqueleto |
| `GET /assets/state` | todos | snapshot: estado y evaluación de cada activo, último valor y estado de cada sensor | Alejandro | ✅ esqueleto |
| `GET /assets/{id}` | todos | configuración + estado + evaluación + alertas abiertas + OT del activo | Alejandro | por hacer |
| `GET /assets/{id}/telemetry?variable=&minutes=15&bucket_s=5` | todos | `[{"bucket": ts, "avg", "min", "max"}]` | Alejandro | por hacer |
| `GET /alerts?status=open\|all&include_secondary=true` | todos | lista ordenada por `score` desc. (Alert) | Carlos | por hacer |
| `GET /alerts/{id}` | todos | Alert + `events` (auditoría) + `children` | Carlos | por hacer |
| `POST /alerts/{id}/work-orders` `{"technician_id","instructions"}` | MANAGER | crea la OT (201) · 409 si ya tiene OT abierta | Carlos | por hacer |
| `GET /technicians` | todos | lista de técnicos | Carlos | por hacer |
| `GET /work-orders?status=&technician_id=&asset_id=` | todos | lista de WorkOrder | Carlos | por hacer |
| `GET /work-orders/{id}` | todos | WorkOrder | Carlos | por hacer |
| `POST /work-orders/{id}/start` | TECHNICIAN | ASSIGNED/REOPENED → IN_PROGRESS; el activo pasa a MAINTENANCE | Carlos | por hacer |
| `POST /work-orders/{id}/save` `{"actions","components","observations"}` | TECHNICIAN | guarda el borrador (UC-4.2 A1) | Carlos | por hacer |
| `POST /work-orders/{id}/complete` `{…igual…}` | TECHNICIAN | IN_PROGRESS → IN_VERIFICATION | Carlos | por hacer |
| `GET /simulation/scenarios` | todos | catálogo (§8.1) con los tipos de activo válidos | Alejandro | por hacer |
| `POST /simulation/inject` `{"scenario","asset_id","sensor_id","ramp_s"}` | MANAGER | 202; publica en `sim/control` y crea `simulation_runs` | Alejandro | ✅ esqueleto (falta el registro) |
| `POST /simulation/repair/{asset_id}` | MANAGER | 202 | Alejandro | ✅ esqueleto |
| `POST /simulation/reset` | MANAGER | 202 | Alejandro | por hacer |
| `GET /simulation/runs` | todos | ejecuciones con sus KPIs (§8.10) | Alejandro | por hacer |

**Roles:** el frontend envía la cabecera `X-Role: OPERATOR|MANAGER|TECHNICIAN` (y `X-Technician-Id` cuando es técnico). El backend la comprueba en las rutas que cambian estado y devuelve 403 si no corresponde. No es seguridad real; sirve para que el flujo de roles sea coherente.

**Errores:** 404 si no existe; 409 si la transición de estado no es válida, con `{"detail": "IN_VERIFICATION → IN_PROGRESS no permitido"}`.

**Objeto Alert:**
```json
{
  "id": 12, "asset_id": "P-01", "sensor_id": null, "category": "MECHANICAL",
  "status": "ACTIVE", "priority": "CRITICAL", "score": 238.8,
  "failure_mode": "PUMP_IMPELLER_WEAR", "s": 8, "o": 4, "d": 4, "rpn": 128,
  "criticality": 5, "impact_factor": 1.6, "hi": 0.62, "eta_s": 95.0, "eta_variable": "flow",
  "diagnosis": {
    "identified": true, "failure_mode": "PUMP_IMPELLER_WEAR", "name": "Desgaste del rodete / cavitación",
    "confidence": 0.971,
    "candidates": [{"code": "PUMP_IMPELLER_WEAR", "name": "...", "probability": 0.971},
                   {"code": "PUMP_FILTER_CLOGGING", "name": "...", "probability": 0.023},
                   {"code": "PUMP_UNKNOWN", "name": "...", "probability": 0.006}],
    "action": "Comprobar NPSH disponible…", "specialty": "MECH",
    "evidence": {"flow": "LOW", "pressure": "LOW", "vibration": "HIGH", "bearing_temp": "NORMAL", "current": "NORMAL"}
  },
  "deviations": {"flow": {"value": 96.1, "d": -0.6, "symptom": "LOW"}, "...": {}},
  "affected_assets": ["CNC-01", "CNC-02", "CNC-03"],
  "parent_alert_id": null, "children": [13, 14, 15],
  "chattering": false, "recurrent": false, "is_simulated": true,
  "created_at": "...", "updated_at": "...", "closed_at": null
}
```

**Objeto WorkOrder:**
```json
{
  "id": 3, "alert_id": 12, "asset_id": "P-01", "technician_id": "T-01", "technician_name": "Laura Martín",
  "status": "IN_VERIFICATION", "instructions": "Prioridad máxima",
  "diagnosis_snapshot": { "...": "copia de alert.diagnosis al crear la OT" },
  "actions": "Sustitución del rodete", "components": "Rodete 160 mm", "observations": "",
  "reopen_count": 1,
  "verification": {"started_at": "...", "evaluations": 7, "result": null, "reason": null},
  "created_at": "...", "started_at": "...", "completed_at": "...", "closed_at": null
}
```

### 6.3 WebSocket `/ws` (servidor → navegador)

| `type` | Cuándo | Campos |
|---|---|---|
| `snapshot` | al conectar | `assets: [{asset_id, state, evaluation}]`, `sensors: {sensor_id: {value, ts, status, fault_code}}` |
| `telemetry` | cada 1 s | `sensors: {…igual…}` |
| `asset_state` | cada 5 s | `assets: [{asset_id, state, status, hi, eta_s, eta_variable, anomaly_score, raw_anomalous, confirmed, deviations}]` |
| `sensor_quality` | cuando cambia | `sensor_id, asset_id, kind: FAULT\|RESTORED, code, value` |
| `alert` | crear o cambiar | `action: created\|updated\|status, alert: Alert` |
| `work_order` | crear o cambiar | `action: created\|updated, work_order: WorkOrder` |
| `sim_status` | cada 10 s o al cambiar | `online, t, active_faults` |
| `sim_run` | al actualizar un KPI | `run: {…fila de simulation_runs…}` |

### 6.4 Contratos internos (Python)

- `twin.on_measurement(msg) -> list[QualityEvent]`, con `QualityEvent = {"sensor_id","asset_id","kind","code","value"}`.
- `twin.check_timeouts() -> list[QualityEvent]`.
- `twin.evaluate(asset_id) -> AssetEvaluation`. Campos en `detection.py`: `status` OK|SUSPENDED|OFFLINE, `confirmed`, `hi`, `deviations`, `eta_s`, `eta_variable`, `state`.
- `twin.in_maintenance: set[str]`: lo modifica el WorkOrderManager.
- `twin.restart_asset(asset_id)`: vacía ventanas y reinicia el detector (verificación).
- `alerts.on_evaluation(ev)`, `alerts.on_quality_event(ev)`, `workorders.on_evaluation(ev)`: los tres son async.

**Orden en cada ciclo de 5 s:** `twin.evaluate` → `alerts.on_evaluation` → `workorders.on_evaluation` → broadcast `asset_state`. Los puntos de enganche están marcados con `# HOOK` en `backend/app/main.py`.

---

## 7. Base de datos

El esquema completo está en el **Anexo B** (validado con el parser de PostgreSQL). Tablas:

| Tabla | Contenido | Quién escribe |
|---|---|---|
| `assets`, `sensors`, `dependencies` | configuración de planta | `seed.py` al arrancar |
| `failure_modes`, `symptoms`, `technicians` | base de conocimiento | `seed.py` |
| `telemetry` (hypertable) | `ts, sensor_id, value` | escritor por lotes (1 s) |
| `asset_state_log` | cambios de estado | gemelo (solo al cambiar) |
| `alerts`, `alert_events` | alertas y auditoría | AlertManager |
| `work_orders` | órdenes de trabajo | WorkOrderManager |
| `simulation_runs` | inyecciones y KPIs | rutas de simulación |

Dos **índices únicos parciales** garantizan las reglas de negocio aunque haya un fallo en el código:
- `alerts_one_open_idx`: una alerta abierta por (activo, categoría, sensor).
- `work_orders_one_open_idx`: una OT abierta por alerta.

---

## 8. Módulos y algoritmos

### 8.1 Simulador (Mario) — **hecho, Anexo D**

- **Modelo:** `valor = nominal + efectos de fallos + acoplamientos + ruido N(0, σ)`.
- **Acoplamiento bomba → CNC:** `T_refrigerante_objetivo = 22 + 20·max(0, 1 − Q/Q_nom)`, con inercia de primer orden (τ = 20 s). La temperatura del husillo suma `0.9 × (T_refrigerante − 22)`.
- **Ciclo de mecanizado:** la corriente del husillo oscila ±0.6 A con un periodo de 90 s.
- **Fallos mecánicos:** la severidad `s` sube linealmente de 0 a 1 en `ramp_s`. Efectos: `mul` → `valor·(1 + k·s)`; `add` → `valor + k·s`.

| Escenario | Activo | Efectos con s = 1 |
|---|---|---|
| PUMP_IMPELLER_WEAR | P-01 | flow ×0.50, pressure ×0.55, vibration +5.5, bearing_temp +2 → **cascada a las 3 CNC** |
| PUMP_BEARING_WEAR | P-01 | vibration +6, bearing_temp +35, current ×1.08 |
| PUMP_FILTER_CLOGGING | P-01 | flow ×0.50, pressure ×0.65, vibration +0.4, current ×0.85 → cascada |
| CNC_TOOL_WEAR | CNC-x | spindle_current ×1.40, spindle_vib +3.5, spindle_temp +12 |
| CNC_SPINDLE_BEARING | CNC-x | spindle_vib +4, spindle_temp +20 |
| SENSOR_STUCK | sensor | valor congelado |
| SENSOR_OUT_OF_RANGE | sensor | 1.5 × máximo físico |
| SENSOR_ERRATIC | sensor | picos de ±4 × salto máximo con probabilidad 0.3 |
| COMM_LOSS | sensor o activo | deja de publicar |

- **`repair(asset_id)`** elimina todos los fallos del activo; **`reset()`** elimina todos los de la planta.
- **`generate.py`** produce datos normales sin esperar en tiempo real, para entrenar.

### 8.2 Calidad de dato (Mario) — **hecho, `quality.py`**

| Regla | Condición | Código |
|---|---|---|
| Fuera de rango | valor fuera de `[phys_min, phys_max]` | SENSOR_OUT_OF_RANGE |
| Congelado | 10 valores idénticos seguidos | SENSOR_STUCK |
| Errático | ≥ 3 saltos > `max_step` en 30 s | SENSOR_ERRATIC |
| Sin comunicación | > 5 s sin mensajes | COMM_LOSS |

- **Estados del sensor:** OK, SUSPECT u OFFLINE.
- **Recuperación:** un sensor SUSPECT vuelve a OK tras 30 s sin incidencias. Un sensor OFFLINE vuelve a OK con el primer mensaje.
- **Exclusión:** un valor de un sensor que no está OK **no entra en la ventana**, y la detección del activo queda **suspendida** (`status = SUSPENDED`) mientras alguno de sus sensores no esté OK. Así se cumple «fallo de sensor ≠ fallo mecánico».
- **Pendiente para Mario:** que `on_value` se llame con `time.monotonic()` (ya lo hace `twin.py`) y probar los 4 escenarios en vivo.

### 8.3 Gemelo digital (Alejandro) — **hecho en lo básico, `twin.py`**

- **Mantiene:** último valor, estado de calidad por sensor, ventanas de 30 valores, detector por activo, estado por activo y `in_maintenance`.
- **Regla de estado:**
  1. MAINTENANCE si el activo está en `in_maintenance`.
  2. OFFLINE si todos sus sensores están OFFLINE.
  3. En otro caso, lo que devuelve `detection.py`.
  4. Si la evaluación está suspendida, se mantiene el estado anterior.
- **Por añadir:**
  - Registrar en `asset_state_log` cuando cambia el estado.
  - Exponer `GET /assets/{id}`.
  - Reiniciar el detector al volver de OFFLINE (ya está).

### 8.4 Detección (Mario) — **hecho, `detection.py` + `training/train.py`**

- **Features por ventana:** media de cada variable + desviación típica de las vibraciones (6 features en la bomba, 5 en las CNC).
- **Modelo:** `IsolationForest(n_estimators=200, random_state=42)`, uno por tipo de activo (las 3 CNC comparten modelo).
  - Se entrena con 60 min de datos normales.
  - Umbral = percentil 99.5 del *anomaly score* (`−score_samples`) en entrenamiento.
- **Anomalía bruta:** `score > umbral` **y** `max|d| ≥ 0.05`.
- **Confirmación:** 3 anomalías brutas seguidas. **Despeje:** 6 evaluaciones normales seguidas.
- **Síntoma por variable:** `HIGH` si d ≥ 0.10, `LOW` si d ≤ −0.10, `NORMAL` en otro caso.

### 8.5 Indicador de salud y predicción (Mario) — **hecho, `detection.py`**

```
d_i  = (x̄_i − nominal_i) / (alarm_high_i − nominal_i)   si x̄_i ≥ nominal_i   (0 si no hay alarma alta)
     = −(nominal_i − x̄_i) / (nominal_i − alarm_low_i)    si x̄_i < nominal_i   (0 si no hay alarma baja)
HI   = 1 − min(1, max_i |d_i|)
ETA_i = (1 − |d_i|) / pendiente_i     (regresión lineal de |d_i| en los últimos 90 s; pendiente > 1e-4/s, R² ≥ 0.8)
ETA   = min_i ETA_i                   (se informa también de la variable)
Estado: CRITICAL si HI ≤ 0.25 o (confirmada y ETA ≤ 120 s); WARNING si confirmada; HEALTHY en otro caso
```

En la interfaz se muestra como **«Previsión: `flow` alcanzará el límite de alarma (80 l/min) en ~1 min 50 s»**.

### 8.6 Diagnóstico (Carlos) — **hecho, `diagnosis.py`**

- **Red bayesiana por tipo de activo:** `FailureMode → {variable_1 … variable_n}`, implementada con pgmpy (`DiscreteBayesianNetwork`, `TabularCPD`, `VariableElimination`).
  - **Prior:** proporcional a O.
  - **CPT:** 0.8 para el síntoma esperado y 0.1 para cada uno de los otros dos. Uniforme para `*_UNKNOWN`.
- **Evidencia:** los síntomas de las variables de sensores válidos.
- **Salida:** las 3 causas más probables con su probabilidad.
  - Si la mejor supera **0.75** y no es UNKNOWN → causa identificada.
  - Si no → «Causa no identificada» y la acción genérica de inspección.
- **Se recalcula en cada evaluación** mientras la alerta está abierta. Por eso una alerta puede nacer como «no identificada» y concretarse 5–35 s después. Es un comportamiento esperado y conviene explicarlo en la demo.
- **Coste:** 0.2 ms por diagnóstico.

### 8.7 Gestor de alertas (Carlos) — **por hacer, `alerts.py`**

**Prioridad:**
```
score = RPN × (C/5) × (1 + 0.25·Σ_{j aguas abajo} C_j/5) × (2 − HI)
CRITICAL si ≥ 150 · WARNING si ≥ 60 · INFO en otro caso
```
`scoring.priority()` ya lo calcula. Para alertas de sensor y comunicación se usa HI = 1.

**Pseudocódigo:**

```python
class AlertManager:
    def __init__(self, db, hub, twin, kb, graph):
        self.open = {}                    # (asset_id, category, sensor_id|None) -> dict Alert (caché de abiertas)
        self.flags = defaultdict(deque)   # asset_id -> deque[(t, raw_anomalous)] últimos 60 s
        self.diagnosers = {t: Diagnoser(t, vars_of_type[t], kb) for t in ("PUMP", "CNC")}
        self.shelved_logged = set()

    async def on_evaluation(self, ev):                      # MECHANICAL
        if ev.status != "OK":
            return
        key = (ev.asset_id, "MECHANICAL", None)
        alert = self.open.get(key)
        chattering = self._update_chattering(ev)            # >5 cambios de raw_anomalous en 60 s
        if not ev.confirmed:
            if alert and alert["status"] == "ACTIVE":       # se despejó sin OT
                await self._set_status(alert, "CLEARED")    # (las secundarias también se despejan así)
            return
        if ev.asset_id in self.twin.in_maintenance:         # state-based alarming
            if alert is None and ev.asset_id not in self.shelved_logged:
                await self._log_event(None, "SHELVED", {"asset_id": ev.asset_id})
                self.shelved_logged.add(ev.asset_id)
            return
        dg = self.diagnosers[asset_type].diagnose({v: x["symptom"] for v, x in ev.deviations.items()})
        parent = None
        if mode(dg)["secondary_candidate"]:
            parent = next((a for a in self._open_mechanical(upstream(G, ev.asset_id))
                           if a["parent_alert_id"] is None), None)
        pr = priority(dg["S"], dg["O"], dg["D"], ev.asset_id, G, ev.hi, thresholds)
        fields = {..., "failure_mode": dg["failure_mode"], "diagnosis": dg, "score": pr["score"],
                  "priority": pr["priority"], "hi": ev.hi, "eta_s": ev.eta_s, "eta_variable": ev.eta_variable,
                  "affected_assets": pr["affected_assets"], "impact_factor": pr["impact_factor"],
                  "parent_alert_id": parent and parent["id"], "chattering": chattering,
                  "deviations": ev.deviations}
        if alert is None:
            alert = await self._create(key, fields)          # INSERT + alert_events CREATED
            if not parent and pr["priority"] != "INFO":
                notify(alert)                                # WS 'alert' action=created -> toast en el frontend
        else:
            changes = diff(alert, fields)                   # failure_mode, priority, parent
            await self._update(alert, fields, changes)      # UPDATE + alert_events DIAGNOSIS_CHANGED / PRIORITY_CHANGED
        await self.hub.broadcast({"type": "alert", "action": "updated" if alert else "created", "alert": alert})

    async def on_quality_event(self, ev):                   # SENSOR / COMMUNICATION
        cat = "COMMUNICATION" if ev["code"] == "COMM_LOSS" else "SENSOR"
        # COMMUNICATION se agrupa por activo (sensor_id=None) con la lista de sensores en diagnosis.sensors
        key = (ev["asset_id"], cat, None if cat == "COMMUNICATION" else ev["sensor_id"])
        if ev["kind"] == "FAULT":
            crear o añadir el sensor a la alerta; S/O/D del modo ev["code"]; HI = 1; acción y especialidad INSTR
        else:  # RESTORED
            quitar el sensor; si no quedan -> status CLEARED
```

**Reglas clave:**
1. **Deduplicación:** una alerta abierta por (activo, categoría, sensor). Su diagnóstico, score y prioridad se **actualizan**; no se crean alertas nuevas.
2. **Cascada:** una alerta es secundaria si su modo tiene `secondary_candidate` y existe una alerta mecánica primaria abierta aguas arriba. Las secundarias **no notifican** y se muestran anidadas bajo la principal (inhibición tipo Alertmanager).
3. **Chattering:** se marca la alerta (`chattering = true`), no se suprime.
4. **Archivado:** con el activo en MAINTENANCE no se crean alertas nuevas.
5. **CLEARED:** una alerta ACTIVE cuya condición se despeja (6 evaluaciones normales) se cierra sola. Una IN_PROGRESS solo la cierra la verificación de la OT.
6. **Auditoría:** todo cambio se registra en `alert_events` con los valores usados (FR 3.1 punto 5).

**Máquina de estados de la alerta:**
```mermaid
stateDiagram-v2
    [*] --> ACTIVE: anomalía confirmada / fallo de sensor
    ACTIVE --> IN_PROGRESS: el jefe crea la OT
    ACTIVE --> CLEARED: condición despejada sin OT / sensor restaurado
    IN_PROGRESS --> IN_PROGRESS: OT reabierta (recurrent = true)
    IN_PROGRESS --> CLOSED: verificación OK
    CLEARED --> [*]
    CLOSED --> [*]
```

### 8.8 Órdenes de trabajo y verificación (Carlos) — **por hacer, `workorders.py`**

```mermaid
stateDiagram-v2
    [*] --> ASSIGNED: POST /alerts/{id}/work-orders
    ASSIGNED --> IN_PROGRESS: técnico inicia (activo -> MAINTENANCE)
    IN_PROGRESS --> IN_VERIFICATION: técnico completa (sale de MAINTENANCE, restart_asset)
    IN_VERIFICATION --> CLOSED: 120 s sin anomalía y ≥ 10 evaluaciones válidas
    IN_VERIFICATION --> REOPENED: anomalía confirmada de nuevo ("Reparación insuficiente")
    REOPENED --> IN_PROGRESS: técnico reanuda
    CLOSED --> [*]
```

```python
class WorkOrderManager:
    async def create(self, alert_id, technician_id, instructions):     # rol MANAGER
        alert abierta y sin OT abierta (si no, 409); copiar alert.diagnosis en diagnosis_snapshot
        INSERT status=ASSIGNED; alert.status = IN_PROGRESS; broadcast work_order + alert

    async def start(self, wo_id):                                      # ASSIGNED|REOPENED -> IN_PROGRESS
        twin.in_maintenance.add(asset); started_at = now()

    async def complete(self, wo_id, actions, components, observations): # IN_PROGRESS -> IN_VERIFICATION
        guardar campos; completed_at = now(); twin.in_maintenance.discard(asset)
        twin.restart_asset(asset)                                      # verificación solo con datos nuevos
        self.verifying[asset] = {"wo_id": wo_id, "t0": monotonic(), "n": 0}

    async def on_evaluation(self, ev):
        v = self.verifying.get(ev.asset_id)
        if not v: return
        if ev.confirmed:                                               # fallo inmediato
            wo.status = REOPENED; wo.reopen_count += 1
            wo.verification = {"result": "FAILED", "reason": "Reparación insuficiente", ...}
            alert.recurrent = True                                     # la alerta sigue IN_PROGRESS
            del self.verifying[ev.asset_id]; notificar al técnico y al jefe
        elif ev.status == "OK":
            v["n"] += 1
        if monotonic() - v["t0"] >= verification_window_s and v["n"] >= 10:
            wo.status = CLOSED; alert.status = CLOSED; closed_at = now()
            del self.verifying[ev.asset_id]; notificar
```

**Tiempos medidos en el prototipo:**
- Si se completa **sin reparar**, la OT se reabre a los **~25 s** (15 s de llenado de ventana + 3 evaluaciones).
- Si se **repara**, se cierra a los **120 s**.
- Las alertas secundarias de las CNC pasan a CLEARED solas unos 100 s después de la reparación, por la inercia térmica del refrigerante.

### 8.9 Persistencia (Alejandro) — **por hacer, `db.py` y `seed.py`**

```python
import asyncpg
from datetime import datetime

class Database:
    def __init__(self, dsn):
        self.dsn, self.pool, self.buffer = dsn, None, []

    async def connect(self):
        self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=5)

    def add_telemetry(self, msg):                       # desde mqtt_loop, por mensaje
        self.buffer.append((datetime.fromisoformat(msg["ts"]), msg["sensor_id"], float(msg["value"])))

    async def flush_telemetry(self):                    # desde periodic_loop, cada 1 s
        if not self.buffer:
            return
        rows, self.buffer = self.buffer, []
        async with self.pool.acquire() as con:
            await con.copy_records_to_table("telemetry", records=rows, columns=["ts", "sensor_id", "value"])

    async def telemetry_history(self, sensor_id, minutes=15, bucket_s=5):
        q = """SELECT time_bucket(make_interval(secs => $3), ts) AS bucket,
                      avg(value) AS avg, min(value) AS min, max(value) AS max
               FROM telemetry
               WHERE sensor_id = $1 AND ts > now() - make_interval(mins => $2)
               GROUP BY bucket ORDER BY bucket"""
        async with self.pool.acquire() as con:
            return [dict(r) for r in await con.fetch(q, sensor_id, minutes, float(bucket_s))]
```

- **Se guarda todo lo recibido**, incluidos los valores fuera de rango: sirven para la auditoría. Lo que se excluye es su uso en la detección, no su almacenamiento.
- **`seed.py`:** `INSERT … ON CONFLICT (id) DO UPDATE SET …` para assets, sensors, dependencies, failure_modes, symptoms y technicians a partir de los dos YAML. Se ejecuta en el `lifespan` antes de arrancar los bucles.
- **Retención:** no hace falta en la demo. Opcionalmente, `SELECT add_retention_policy('telemetry', INTERVAL '7 days');`.

### 8.10 KPIs de simulación (Alejandro) — **por hacer**

- Al inyectar: `INSERT simulation_runs (scenario, asset_id, sensor_id, ramp_s)`.
- Al crear la primera alerta de ese activo después de la inyección: `first_alert_at`.
- Cuando el diagnóstico se estabiliza (identificado): `diagnosed_mode` y `diagnosis_correct = (diagnosed_mode == scenario)`.
- Cuando HI llega a 0 por primera vez: `alarm_limit_at`.
- El panel de simulación muestra: **latencia de detección** = `first_alert_at − injected_at`, **antelación** = `alarm_limit_at − first_alert_at` y **diagnóstico correcto** (✓/✗).

---

## 9. Frontend (Clara)

**Stack:** React 18 + Vite 5 + ECharts (`echarts-for-react`). Sin librería de componentes: CSS sencillo. La base probada está en el **Anexo G**: `store.jsx` (REST + WebSocket con reconexión), `PlantLayout.jsx` (SVG) y `TrendChart.jsx` (histórico + tiempo real + límites). Compila y se ha probado contra el backend real.

### 9.1 Pantallas

| Vista | Contenido | Rol |
|---|---|---|
| **Cabecera** (siempre) | Logo · selector de rol (Operador / Jefe de mantenimiento / Técnico + selector de técnico) · estado de la conexión WS · banda **«DATOS SIMULADOS»** con los escenarios activos (`sim_status`) · avisos (toasts) | todos |
| **Planta** | `PlantLayout` (colores + texto de estado + insignia «!» si hay sensores no fiables) · contador de alertas por prioridad · al pulsar un activo se abre el **panel del activo** | todos |
| **Panel del activo** | Estado, HI (barra 0–1), **previsión** («`flow` alcanzará 80 l/min en ~1:50») · tabla de variables (valor, nominal, límites, barra de d, síntoma, estado del sensor) · una `TrendChart` por variable · alertas abiertas del activo · historial de OT | todos |
| **Alertas** | Lista ordenada por score; chips de prioridad; secundarias anidadas («3 alertas derivadas»); filtros por estado y categoría | todos |
| **Detalle de alerta** | Causa más probable + barra de confianza + 3 candidatas · acción recomendada y especialidad · desglose **RPN (S·O·D) × C/5 × impacto × (2−HI) = score** · activos afectados · variables desviadas · historial de cambios (`events`) · botón **Crear OT** (solo jefe) | todos |
| **Órdenes de trabajo** | Jefe: tabla de todas. Técnico: «Mis órdenes», con Iniciar / Guardar borrador / Completar (acciones, componentes, observaciones) y aviso destacado **«Reparación insuficiente»** si está reabierta. Estado de verificación con cuenta atrás | jefe / técnico |
| **Simulación** | Formulario: escenario → activo (filtrado por tipo) → sensor (solo escenarios de sensor) → rampa (60–600 s, por defecto 240) · botones Inyectar / Reparar activo / Reset · fallos activos con su severidad · tabla de ejecuciones con KPIs | jefe |

### 9.2 Reglas de interfaz

- **Colores de estado:** `HEALTHY #2e7d32`, `WARNING #f9a825`, `CRITICAL #c62828`, `OFFLINE #9e9e9e`, `MAINTENANCE #1565c0`. Siempre con texto, nunca solo color (NFR-11).
- **Prioridades:** CRITICAL rojo, WARNING ámbar, INFO gris azulado.
- **Toasts:** solo para alertas **primarias** CRITICAL o WARNING recién creadas, OT asignada al técnico seleccionado y verificación fallida o correcta.
- **Gráficas:** 15 min de histórico (REST, buckets de 5 s) + valores en vivo (WS, 1 Hz), con líneas de alarma y nominal.
- **Navegación:** pestañas simples (estado `view` en `App.jsx`). No hace falta router.

### 9.3 Cómo trabajar sin esperar al backend

El esqueleto del backend ya sirve `layout`, `assets/state`, `/ws` y la inyección. Clara puede trabajar desde el día 2 con `docker compose up` y datos reales. Mientras no existan `/alerts` y `/work-orders`, el store los trata como listas vacías. Para maquetar las vistas de alertas y OT antes de que estén, usad los objetos JSON del §6.2 como datos de ejemplo en un fichero `src/mock.js`.

---

## 10. Validación del prototipo (= criterios de aceptación)

Resultados obtenidos ejecutando el código de los anexos: `tools/replay.py` en tiempo simulado y prueba en vivo con broker MQTT. Los tiempos son desde la inyección; rampa de 240 s salvo que se indique.

| Escenario | Primera alerta | Diagnóstico estable | CRITICAL | Notas |
|---|---|---|---|---|
| 60 min normales (otra semilla) | — | — | — | **0 falsas alarmas** |
| PUMP_IMPELLER_WEAR | 35 s (HI 0.86; nace «no identificada») | 40 s, rodete 0.97 | 80 s (ETA 111 s, flow) | CNC en WARNING a los 45–50 s, **secundarias de P-01**; CNC en CRITICAL a los ~115 s |
| PUMP_BEARING_WEAR | 35 s | 40 s, rodamiento 0.95 | 105 s | sin cascada (el caudal no cambia) |
| PUMP_FILTER_CLOGGING | 35 s | 70 s, filtro 0.99 | 80 s | antes de los 70 s sale «no identificada»: hasta que la corriente baja no se distingue del rodete. Buen ejemplo de diagnóstico diferencial |
| CNC_TOOL_WEAR (CNC-02) | 35 s (INFO, no identificada) | 45 s, herramienta 0.87 → 0.93 | 105 s | prioridad WARNING → CRITICAL a los 165 s |
| CNC_SPINDLE_BEARING (CNC-03) | 35 s | 40 s, rodamiento husillo 0.78 | 90 s | estable |
| SENSOR_STUCK (P-01-pressure) | 9 s | — | — | detección suspendida, **sin alerta mecánica**; restaurado 29 s tras reparar |
| SENSOR_OUT_OF_RANGE | < 1 s | — | — | ídem |
| SENSOR_ERRATIC (P-01-flow) | 5 s | — | — | ídem |
| COMM_LOSS (CNC-03 entera) | 5 s → OFFLINE | — | — | vuelve al instante al reparar |
| OT completada **sin** reparar | — | — | — | reabierta a los **25 s** |
| OT completada **tras** reparar | — | — | — | cerrada a los **120 s** |
| En vivo (MQTT real, rampa 120 s) | 31 s (WARNING) | — | 56 s | WebSocket y frontend sin errores |

**Criterios de aceptación de la demo** (comprobar con `tools/replay.py all` y en vivo):
1. 0 alertas mecánicas en 60 min normales.
2. Primera alerta ≤ 60 s con rampa de 240 s en los 5 escenarios mecánicos.
3. Diagnóstico correcto con confianza ≥ 0.75 en ≤ 60 s desde la primera alerta.
4. Las alertas de las CNC durante un fallo de bomba quedan como secundarias.
5. Fallos de sensor detectados en ≤ 10 s y sin alerta mecánica asociada.
6. Ciclo de OT: reapertura si no se repara; cierre a los 120 s si se repara.
7. Telemetría en pantalla en ≤ 2 s.

---

## 11. Pruebas

- **Unitarias** (`backend/tests/test_core.py`, Anexo F): **12 tests que pasan**. Cubren calidad de dato, desviación, persistencia, ETA, diagnóstico de cada modo y ejemplos de prioridad. Ampliar con:
  - `test_alerts.py`: deduplicación (dos evaluaciones → una alerta), alerta secundaria, archivado en MAINTENANCE, chattering marcado, CLEARED, agrupación de COMM_LOSS por activo.
  - `test_workorders.py`: transiciones válidas; inválidas → 409; reapertura inmediata; cierre a los 120 s. Usar un reloj inyectable en lugar de `time.monotonic()` directamente.
- **Aceptación offline:** `python tools/replay.py all` (~1 min). Ejecutar antes de cada merge que toque `detection.py`, `diagnosis.py`, `quality.py`, `scoring.py`, el simulador o los YAML.
- **Extremo a extremo (manual):** el guion del §13 completo, al final de cada hito.

---

## 12. Reparto y calendario

### 12.1 Tareas

| ID | Tarea | Resp. | Días | Depende de | Criterio de aceptación |
|---|---|---|---|---|---|
| **A1** | Repositorio, docker-compose, Dockerfiles, README con §4 | Alejandro | 1 | — | `docker compose up` arranca los 4 servicios |
| **A2** | `seed.py` YAML → BD | Alejandro | 2 | A1 | tablas de configuración pobladas |
| **A3** | Integrar `twin.py` + `main.py` (esqueleto) en el repo | Alejandro | 2 | A1, M1 | `GET /assets/state` con valores en vivo |
| **A4** | `db.py`: escritor de telemetría + historial + `asset_state_log` | Alejandro | 3–5 | A2 | 17 filas/s en `telemetry`; `GET /assets/{id}/telemetry` |
| **A5** | `GET /assets/{id}`, `GET /simulation/scenarios`, `/reset`, cabeceras de rol | Alejandro | 5–7 | A3 | rutas del §6.2 |
| **A6** | `simulation_runs` + KPIs + evento `sim_run` | Alejandro | 8–10 | K3 | KPIs correctos en el escenario de la bomba |
| **A7** | Responsable de integración: checklist por hito, máquina de la demo, imágenes descargadas | Alejandro | 11–15 | todo | demo arranca sin red en < 5 min |
| **M1** | Simulador en el repo (Anexo D) y prueba de los 9 escenarios en vivo | Mario | 1–2 | A1 | tráfico MQTT correcto; `sim/status` |
| **M2** | `quality.py` integrado + tests + prueba en vivo de sensor y comunicación | Mario | 3–4 | A3 | criterios 5 del §10 |
| **M3** | Pipeline de entrenamiento en contenedor + modelos | Mario | 3–4 | M1 | modelos cargan en el backend |
| **M4** | Detección/HI/ETA en vivo; ajuste fino si hiciera falta (siempre con replay) | Mario | 5–9 | M3 | criterios 1–2 del §10 en vivo |
| **M5** | `tools/replay.py` en CI local; tabla de NFR medidos para el documento (§4.7) | Mario | 9–12 | M4 | tabla con valores reales |
| **M6** (P2) | Evaluación offline en SKAB (precision/recall/F1 de Isolation Forest) | Mario | 11–13 | M3 | informe de una página |
| **K1** | Revisión de `knowledge_base.yaml` (acciones, especialidades, técnicos) | Carlos | 1–2 | — | YAML final |
| **K2** | Tests de `diagnosis.py` y `scoring.py` (ya existen) + casos límite | Carlos | 2–3 | — | tests verdes |
| **K3** | `alerts.py` (§8.7) + persistencia + eventos WS | Carlos | 4–9 | A4, M4 | criterios 3–4 del §10; `test_alerts.py` |
| **K4** | Alertas de sensor y comunicación (agrupación COMM por activo) | Carlos | 7–9 | M2, K3 | una sola alerta COMM al caer CNC-03 entera |
| **K5** | Rutas REST de alertas y técnicos | Carlos | 8–10 | K3 | §6.2 |
| **K6** | `workorders.py` + rutas + verificación | Carlos | 9–12 | K3 | criterio 6 del §10; `test_workorders.py` |
| **F1** | Base Vite/React (Anexo G) + cabecera + selector de rol + `api.js` (fetch con cabeceras `X-Role`/`X-Technician-Id`) | Clara | 1–3 | — | conectado al WS del esqueleto |
| **F2** | Vista Planta + panel del activo (tabla de variables, HI, previsión, gráficas) | Clara | 3–8 | A3, A4 | colores y gráficas en vivo |
| **F3** | Alertas + detalle (diagnóstico, desglose del score, secundarias) | Clara | 7–10 | K5 (mock antes) | §9.1 |
| **F4** | Órdenes de trabajo (jefe y técnico) | Clara | 10–12 | K6 (mock antes) | ciclo completo desde la interfaz |
| **F5** | Panel de simulación + KPIs | Clara | 10–12 | A5, A6 | inyectar y reparar desde la interfaz |
| **F6** | Pulido, toasts y ensayo del guion | Clara (+todos) | 13–14 | — | guion sin tocar la terminal |
| **DOC** | Aplicar `PIRIS_H3_cambios_documento.md` (cada uno sus apartados) | todos | 11–14 | — | checklist del §3 de ese documento |

### 12.2 Calendario e hitos

| Semana | Días | Hito al final | Qué se ve |
|---|---|---|---|
| **1** | 1–2 | **H0 — Esqueleto vivo** | `docker compose up` → simulador publicando → `GET /assets/state` en vivo → frontend con el plano coloreado |
| | 3–5 | **H1 — Datos en pantalla** | Telemetría en TimescaleDB; panel del activo con gráficas (histórico + vivo); inyección por `curl` cambia los colores; fallos de sensor visibles |
| **2** | 6–10 | **H2 — Inteligencia** | Inyectar desde la interfaz → alerta priorizada con diagnóstico y previsión; secundarias anidadas; alertas de sensor y comunicación; tests de alertas verdes |
| **3** | 11–13 | **H3 — Ciclo completo (congelación de funcionalidades el día 13)** | OT de principio a fin con reapertura y cierre; KPIs de simulación; documento actualizado |
| | 14 | Ensayos | 2 ensayos completos del guion; corrección de errores; **vídeo de respaldo grabado** |
| | 15 | **Demo** | — |

Si un hito se retrasa, se recorta según la prioridad **P0 → P1 → P2**:
- **P0 (imprescindible):** H0, H1, alertas mecánicas con diagnóstico y previsión, fallos de sensor, OT básica con verificación.
- **P1:** secundarias anidadas, KPIs de simulación, toasts, borrador de OT, escenarios de filtro y rodamientos.
- **P2:** SKAB, exportación AAS JSON, chattering en interfaz.

---

## 13. Guion de la demo (~8 min)

Preparación: `docker compose up` 5 min antes (para que las ventanas se llenen) · frontend abierto en «Planta» · rol Jefe · rampa por defecto 240 s (120 s si vamos justos de tiempo).

| Min. | Acción | Qué se cuenta |
|---|---|---|
| 0:00 | Plano en verde, banda «DATOS SIMULADOS» | 4 activos, 17 sensores a 1 Hz; la bomba alimenta a las 3 CNC |
| 0:40 | Abrir P-01: valores, límites, gráficas, HI = 1 | Gemelo digital: estado y contexto de cada activo |
| 1:10 | Simulación → `PUMP_IMPELLER_WEAR` en P-01 → volver a Planta | Degradación progresiva de 4 minutos |
| ~1:45 | P-01 pasa a amarillo; aparece la alerta («no identificada» → en segundos **«Desgaste del rodete / cavitación 97 %»**) | Detección temprana con HI ≈ 0.86, mucho antes del límite de alarma; diagnóstico que se concreta cuando aparecen los síntomas |
| ~2:15 | Las CNC pasan a amarillo; sus alertas salen **anidadas bajo P-01** sin notificar | Cascada y reducción de la avalancha de alarmas (ISA-18.2 / EEMUA 191) |
| ~2:40 | Detalle de la alerta: **previsión** «flow alcanzará 80 l/min en ~1:50», desglose RPN 128 × 1 × 1.6 × (2−HI), acción recomendada | Predicción + priorización explicable + prescripción |
| 3:20 | Crear OT → Laura Martín (Mecánico), formulario prellenado. Cambiar a rol Técnico → **Iniciar** → P-01 en **azul** | Del diagnóstico a la orden sin reescribir nada; archivado durante el mantenimiento |
| 4:00 | **Completar sin reparar** («supongamos que el técnico no lo ha resuelto») | — |
| ~4:25 | OT **reabierta: «Reparación insuficiente»** | La verificación automática detecta que el problema persiste |
| 4:40 | Simulación → **Reparar P-01**; técnico → Completar | El técnico sustituye el rodete |
| 4:50 | Mientras verifica: `SENSOR_STUCK` en `CNC-02-spindle_vib` y `COMM_LOSS` en CNC-03 | En ≤ 10 s: insignia «!» y alerta de **instrumentación**, sin avería mecánica; CNC-03 en gris |
| 6:00 | Reparar CNC-02 y CNC-03 | Las alertas de sensor y comunicación se cierran solas |
| ~6:50 | **OT cerrada**, alerta cerrada; las CNC vuelven a verde según se enfría el refrigerante | Ciclo completo verificado |
| 7:20 | Simulación → tabla de KPIs: detección 35 s, antelación ~2 min, diagnóstico ✓ | Cómo se valida el sistema |
| 7:45 | Cierre: arquitectura objetivo (Kafka, LSTM, AAS) y limitaciones | Honestidad sobre el alcance |

**Plan B:** si algo falla en directo, se pone el vídeo grabado el día 14 y se sigue hablando sobre él.

---

## 14. Riesgos

| Riesgo | Prob. | Mitigación |
|---|---|---|
| La integración llega tarde | Media | Esqueleto funcional desde el día 1 (anexos); contratos congelados; integración diaria |
| Sobrecarga del frontend (una sola persona) | Alta | Base probada (Anexo G); mocks con el JSON del §6.2; Alejandro ayuda en F5 los días 11–12; sin 3D ni pan/zoom |
| Alguien «ajusta» parámetros y rompe la detección | Media | Regla 3 del §1: `replay.py all` obligatorio |
| Modelo entrenado con otra versión de scikit-learn | Baja | Entrenar dentro del contenedor del backend (§4.1) |
| El diagnóstico parpadea entre dos causas | Baja | Confianza mínima 0.75 (validado). Si aparece, histéresis: cambiar de causa solo si la nueva lidera 2 evaluaciones seguidas |
| La demo dura demasiado | Media | `ramp_s` = 120 en el guion; KPIs ya calculados |
| Red o portátil el día de la demo | Media | Todo local; imágenes Docker descargadas; vídeo de respaldo |
| «Validáis con datos de vuestro propio simulador» | Alta (pregunta del tribunal) | Tarea M6 (SKAB) y declararlo como limitación |

---

## Anexos — Código y configuración de referencia (probados)

Todo lo que sigue se ha ejecutado:
- Los tests unitarios pasan (12/12).
- `tools/replay.py` reproduce la tabla del §10.
- El esqueleto backend + simulador se ha probado con un broker MQTT real.
- El frontend compila con Vite y se ha visto funcionando contra el backend en un navegador headless.

Versiones probadas: Python 3.13, numpy 2.5.3, scikit-learn 1.9.1, pgmpy 1.1.2, networkx 3.7, fastapi 0.162.0, aiomqtt 2.5.1, paho-mqtt 2.1.0, asyncpg 0.32.0, React 18.3.1, Vite 5.4.11, ECharts 5.5.1.

---

## Anexo A — Configuración

Ficheros *seed*. Además, crear `__init__.py` vacíos en `simulator/sim/`, `backend/app/`, `backend/app/training/` y `backend/tests/`.

### `config/plant_config.yaml`

```yaml
# PIRIS demo — configuración de planta (seed). La fuente de verdad en ejecución es PostgreSQL.
timing:
  sample_period_s: 1          # el simulador publica 1 valor/s por sensor
  eval_period_s: 5            # cada 5 s se evalúa cada activo
  window_s: 30                # ventana deslizante para features
  sensor_timeout_s: 5         # sin datos durante 5 s -> sensor OFFLINE
  persistence_evals: 3        # 3 evaluaciones anómalas seguidas -> anomalía confirmada
  clear_evals: 6              # 6 evaluaciones normales seguidas -> anomalía despejada
  min_deviation_gate: 0.05    # |d| mínimo para confirmar (evita falsas alarmas puramente estadísticas)
  symptom_threshold: 0.10     # |d| >= 0.10 -> síntoma HIGH/LOW
  hi_critical: 0.25           # HI <= 0.25 -> CRITICAL
  eta_critical_s: 120         # predicción de cruce de límite < 120 s -> CRITICAL
  trend_window_evals: 18      # 18 evaluaciones (90 s) para la regresión de tendencia
  trend_min_r2: 0.80
  verification_window_s: 120  # ventana de verificación post-reparación
  verification_grace_s: 30    # se ignoran los primeros 30 s (la ventana aún contiene datos previos)
  chattering_max_transitions: 5
  chattering_window_s: 60

priority_thresholds:
  CRITICAL: 150
  WARNING: 60

assets:
  - id: P-01
    name: Bomba de refrigeración
    type: PUMP
    area: cooling
    category: AUXILIARY
    criticality: 5
    layout: {x: 110, y: 200}
    sensors:
      - {variable: flow,         unit: l/min, nominal: 120.0, noise_sd: 1.5,  alarm_low: 80.0, alarm_high: 150.0, phys_min: 0,   phys_max: 300, max_step: 15}
      - {variable: pressure,     unit: bar,   nominal: 4.0,   noise_sd: 0.05, alarm_low: 2.8,  alarm_high: 5.5,   phys_min: 0,   phys_max: 16,  max_step: 0.6}
      - {variable: vibration,    unit: mm/s,  nominal: 2.0,   noise_sd: 0.15, alarm_low: null, alarm_high: 7.1,   phys_min: 0,   phys_max: 50,  max_step: 1.5}
      - {variable: bearing_temp, unit: °C,    nominal: 50.0,  noise_sd: 0.4,  alarm_low: null, alarm_high: 80.0,  phys_min: -20, phys_max: 200, max_step: 4}
      - {variable: current,      unit: A,     nominal: 15.0,  noise_sd: 0.2,  alarm_low: 10.0, alarm_high: 19.0,  phys_min: 0,   phys_max: 100, max_step: 2}

  - id: CNC-01
    name: Fresadora CNC 1
    type: CNC
    area: machining
    category: PRODUCTION
    criticality: 5
    layout: {x: 420, y: 80}
    sensors: &cnc_sensors
      - {variable: coolant_temp,    unit: °C,   nominal: 22.0, noise_sd: 0.2,  alarm_low: null, alarm_high: 30.0, phys_min: -10, phys_max: 120, max_step: 2}
      - {variable: spindle_temp,    unit: °C,   nominal: 35.0, noise_sd: 0.3,  alarm_low: null, alarm_high: 55.0, phys_min: -10, phys_max: 150, max_step: 3}
      - {variable: spindle_vib,     unit: mm/s, nominal: 1.5,  noise_sd: 0.1,  alarm_low: null, alarm_high: 4.5,  phys_min: 0,   phys_max: 50,  max_step: 1}
      - {variable: spindle_current, unit: A,    nominal: 20.0, noise_sd: 0.4,  alarm_low: null, alarm_high: 28.0, phys_min: 0,   phys_max: 100, max_step: 4}

  - id: CNC-02
    name: Fresadora CNC 2
    type: CNC
    area: machining
    category: PRODUCTION
    criticality: 4
    layout: {x: 420, y: 200}
    sensors: *cnc_sensors

  - id: CNC-03
    name: Fresadora CNC 3
    type: CNC
    area: machining
    category: PRODUCTION
    criticality: 3
    layout: {x: 420, y: 320}
    sensors: *cnc_sensors

dependencies:
  - {source: P-01, target: CNC-01, kind: coolant_supply}
  - {source: P-01, target: CNC-02, kind: coolant_supply}
  - {source: P-01, target: CNC-03, kind: coolant_supply}
```

### `config/knowledge_base.yaml`

```yaml
# PIRIS demo — base de conocimiento (tabla FMEA + síntomas). Vocabulario inspirado en ISO 14224.
# S, O, D en escala 1-10 (AIAG-VDA). O alimenta también la probabilidad a priori del diagnóstico.
# symptoms: estado esperado de cada variable cuando ocurre el modo (LOW / NORMAL / HIGH).
symptom_model:
  p_expected: 0.80        # P(síntoma observado = esperado | modo)
  p_other: 0.10           # P(cada uno de los otros dos estados | modo)
  min_confidence: 0.75    # por debajo -> "causa no identificada"

failure_modes:
  # ---------------- BOMBA ----------------
  - code: PUMP_IMPELLER_WEAR
    asset_type: PUMP
    category: MECHANICAL
    name: Desgaste del rodete / cavitación
    S: 8
    O: 4
    D: 4
    specialty: MECH
    action: >-
      Comprobar NPSH disponible (nivel del depósito, válvula de aspiración abierta).
      Inspeccionar el rodete por erosión/cavitación y sustituirlo si procede.
    symptoms: {flow: LOW, pressure: LOW, vibration: HIGH, bearing_temp: NORMAL, current: NORMAL}

  - code: PUMP_BEARING_WEAR
    asset_type: PUMP
    category: MECHANICAL
    name: Desgaste de rodamiento del motor/bomba
    S: 7
    O: 5
    D: 3
    specialty: MECH
    action: >-
      Verificar lubricación del rodamiento. Análisis espectral de vibraciones.
      Planificar sustitución del rodamiento del lado accionamiento.
    symptoms: {flow: NORMAL, pressure: NORMAL, vibration: HIGH, bearing_temp: HIGH, current: HIGH}

  - code: PUMP_FILTER_CLOGGING
    asset_type: PUMP
    category: MECHANICAL
    name: Obstrucción del filtro de aspiración
    S: 6
    O: 6
    D: 3
    specialty: FLUID
    action: >-
      Limpiar o sustituir el filtro de aspiración. Purgar el circuito y comprobar el estado del refrigerante.
    symptoms: {flow: LOW, pressure: LOW, vibration: NORMAL, bearing_temp: NORMAL, current: LOW}

  - code: PUMP_UNKNOWN
    asset_type: PUMP
    category: MECHANICAL
    name: Causa no identificada
    secondary_candidate: true   # puede ser consecuencia de un fallo aguas arriba
    S: 5
    O: 2
    D: 5
    specialty: MECH
    action: Inspección general de la bomba y revisión de las variables desviadas.
    symptoms: {}           # vacío = distribución uniforme (modo "cajón de sastre")

  # ---------------- CNC ----------------
  - code: CNC_TOOL_WEAR
    asset_type: CNC
    category: MECHANICAL
    name: Desgaste de herramienta de corte
    S: 6
    O: 6
    D: 3
    specialty: TOOL
    action: >-
      Sustituir la herramienta de corte. Revisar parámetros de corte (avance y velocidad) y vida útil configurada.
    symptoms: {coolant_temp: NORMAL, spindle_temp: HIGH, spindle_vib: HIGH, spindle_current: HIGH}

  - code: CNC_SPINDLE_BEARING
    asset_type: CNC
    category: MECHANICAL
    name: Desgaste de rodamientos del husillo
    S: 8
    O: 3
    D: 4
    specialty: MECH
    action: >-
      Análisis de vibraciones del cabezal. Revisar precarga y lubricación de rodamientos del husillo.
    symptoms: {coolant_temp: NORMAL, spindle_temp: HIGH, spindle_vib: HIGH, spindle_current: NORMAL}

  - code: CNC_INSUFFICIENT_COOLING
    asset_type: CNC
    category: MECHANICAL
    name: Refrigeración insuficiente
    secondary_candidate: true
    S: 5
    O: 4
    D: 3
    specialty: FLUID
    action: >-
      Verificar el suministro de refrigerante (bomba P-01, filtro, válvulas) y la concentración de taladrina.
    symptoms: {coolant_temp: HIGH, spindle_temp: HIGH, spindle_vib: NORMAL, spindle_current: NORMAL}

  - code: CNC_UNKNOWN
    asset_type: CNC
    category: MECHANICAL
    name: Causa no identificada
    secondary_candidate: true
    S: 5
    O: 2
    D: 5
    specialty: MECH
    action: Inspección general de la máquina y revisión de las variables desviadas.
    symptoms: {}

  # ---------------- INSTRUMENTACIÓN / COMUNICACIONES (cualquier activo) ----------------
  - code: SENSOR_OUT_OF_RANGE
    asset_type: ANY
    category: SENSOR
    name: Valor físicamente imposible
    S: 4
    O: 4
    D: 2
    specialty: INSTR
    action: Revisar cableado y alimentación del sensor; recalibrar o sustituir.
  - code: SENSOR_STUCK
    asset_type: ANY
    category: SENSOR
    name: Sensor congelado (valor constante)
    S: 4
    O: 4
    D: 3
    specialty: INSTR
    action: Comprobar el transmisor y el convertidor A/D; reiniciar o sustituir el sensor.
  - code: SENSOR_ERRATIC
    asset_type: ANY
    category: SENSOR
    name: Lecturas erráticas (picos)
    S: 4
    O: 4
    D: 3
    specialty: INSTR
    action: Revisar apantallamiento y conexiones del sensor; comprobar interferencias.
  - code: COMM_LOSS
    asset_type: ANY
    category: COMMUNICATION
    name: Pérdida de comunicación
    S: 5
    O: 3
    D: 2
    specialty: INSTR
    action: Comprobar alimentación del dispositivo, red y gateway; revisar el broker MQTT.

specialties:
  MECH: Mecánico
  FLUID: Fluidos / refrigeración
  TOOL: Herramientas / operario CNC
  INSTR: Instrumentación y comunicaciones

technicians:
  - {id: T-01, name: Laura Martín, specialty: MECH}
  - {id: T-02, name: Javier Ruiz, specialty: INSTR}
  - {id: T-03, name: Ana López, specialty: FLUID}
  - {id: T-04, name: Pablo Sanz, specialty: TOOL}
```

---

## Anexo B — Esquema de base de datos


### `db/init/001_schema.sql`

```sql
-- PIRIS demo — esquema PostgreSQL 16 + TimescaleDB. Se ejecuta automáticamente al crear el contenedor.
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---------- Configuración de planta (seed desde config/plant_config.yaml) ----------
CREATE TABLE assets (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    type        TEXT NOT NULL CHECK (type IN ('PUMP', 'CNC')),
    area        TEXT NOT NULL,
    category    TEXT NOT NULL CHECK (category IN ('AUXILIARY', 'PRODUCTION')),
    criticality SMALLINT NOT NULL CHECK (criticality BETWEEN 1 AND 5),
    x           REAL NOT NULL,
    y           REAL NOT NULL
);

CREATE TABLE sensors (
    id          TEXT PRIMARY KEY,                 -- <asset_id>-<variable>, p.ej. P-01-flow
    asset_id    TEXT NOT NULL REFERENCES assets(id),
    variable    TEXT NOT NULL,
    unit        TEXT NOT NULL,
    nominal     DOUBLE PRECISION NOT NULL,
    noise_sd    DOUBLE PRECISION NOT NULL,
    alarm_low   DOUBLE PRECISION,
    alarm_high  DOUBLE PRECISION,
    phys_min    DOUBLE PRECISION NOT NULL,
    phys_max    DOUBLE PRECISION NOT NULL,
    max_step    DOUBLE PRECISION NOT NULL,
    UNIQUE (asset_id, variable)
);

CREATE TABLE dependencies (
    source_id TEXT NOT NULL REFERENCES assets(id),
    target_id TEXT NOT NULL REFERENCES assets(id),
    kind      TEXT NOT NULL,
    PRIMARY KEY (source_id, target_id)
);

-- ---------- Base de conocimiento (seed desde config/knowledge_base.yaml) ----------
CREATE TABLE failure_modes (
    code       TEXT PRIMARY KEY,
    asset_type TEXT NOT NULL,                      -- PUMP | CNC | ANY
    category   TEXT NOT NULL CHECK (category IN ('MECHANICAL', 'SENSOR', 'COMMUNICATION')),
    name       TEXT NOT NULL,
    s          SMALLINT NOT NULL CHECK (s BETWEEN 1 AND 10),
    o          SMALLINT NOT NULL CHECK (o BETWEEN 1 AND 10),
    d          SMALLINT NOT NULL CHECK (d BETWEEN 1 AND 10),
    specialty  TEXT NOT NULL,
    action     TEXT NOT NULL
);

CREATE TABLE symptoms (
    mode_code TEXT NOT NULL REFERENCES failure_modes(code),
    variable  TEXT NOT NULL,
    expected  TEXT NOT NULL CHECK (expected IN ('LOW', 'NORMAL', 'HIGH')),
    PRIMARY KEY (mode_code, variable)
);

CREATE TABLE technicians (
    id        TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    specialty TEXT NOT NULL
);

-- ---------- Telemetría (serie temporal) ----------
CREATE TABLE telemetry (
    ts        TIMESTAMPTZ NOT NULL,
    sensor_id TEXT NOT NULL,
    value     DOUBLE PRECISION NOT NULL
);
SELECT create_hypertable('telemetry', 'ts', if_not_exists => TRUE);
CREATE INDEX telemetry_sensor_ts_idx ON telemetry (sensor_id, ts DESC);

-- Registro de estados de activo (postcondición de UC-1.2)
CREATE TABLE asset_state_log (
    ts       TIMESTAMPTZ NOT NULL DEFAULT now(),
    asset_id TEXT NOT NULL REFERENCES assets(id),
    state    TEXT NOT NULL,
    hi       REAL
);

-- ---------- Alertas ----------
CREATE TABLE alerts (
    id              BIGSERIAL PRIMARY KEY,
    asset_id        TEXT NOT NULL REFERENCES assets(id),
    sensor_id       TEXT,                           -- solo alertas SENSOR / COMMUNICATION
    category        TEXT NOT NULL CHECK (category IN ('MECHANICAL', 'SENSOR', 'COMMUNICATION')),
    status          TEXT NOT NULL DEFAULT 'ACTIVE'
                    CHECK (status IN ('ACTIVE', 'IN_PROGRESS', 'CLOSED', 'CLEARED')),
    priority        TEXT NOT NULL CHECK (priority IN ('CRITICAL', 'WARNING', 'INFO')),
    score           REAL NOT NULL,
    failure_mode    TEXT REFERENCES failure_modes(code),
    s               SMALLINT, o SMALLINT, d SMALLINT,
    criticality     SMALLINT NOT NULL,
    impact_factor   REAL NOT NULL DEFAULT 1,
    hi              REAL,
    eta_s           REAL,
    eta_variable    TEXT,
    diagnosis       JSONB,                          -- salida completa del Diagnoser
    affected_assets TEXT[] NOT NULL DEFAULT '{}',
    parent_alert_id BIGINT REFERENCES alerts(id),  -- alerta secundaria (cascada) -> inhibida
    chattering      BOOLEAN NOT NULL DEFAULT FALSE,
    recurrent       BOOLEAN NOT NULL DEFAULT FALSE,
    is_simulated    BOOLEAN NOT NULL DEFAULT TRUE,  -- en la demo todo viene del simulador
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at       TIMESTAMPTZ
);
-- Deduplicación: como máximo UNA alerta abierta por (activo, categoría, sensor)
CREATE UNIQUE INDEX alerts_one_open_idx ON alerts (asset_id, category, COALESCE(sensor_id, ''))
    WHERE status IN ('ACTIVE', 'IN_PROGRESS');

-- Auditoría: cada creación / cambio de prioridad / cambio de diagnóstico / cambio de estado (FR 3.1 punto 5)
CREATE TABLE alert_events (
    id       BIGSERIAL PRIMARY KEY,
    alert_id BIGINT NOT NULL REFERENCES alerts(id),
    ts       TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind     TEXT NOT NULL,                         -- CREATED | PRIORITY_CHANGED | DIAGNOSIS_CHANGED | STATUS_CHANGED | SHELVED
    detail   JSONB
);

-- ---------- Órdenes de trabajo ----------
CREATE TABLE work_orders (
    id                      BIGSERIAL PRIMARY KEY,
    alert_id                BIGINT NOT NULL REFERENCES alerts(id),
    asset_id                TEXT NOT NULL REFERENCES assets(id),
    technician_id           TEXT NOT NULL REFERENCES technicians(id),
    status                  TEXT NOT NULL DEFAULT 'ASSIGNED'
                            CHECK (status IN ('ASSIGNED', 'IN_PROGRESS', 'IN_VERIFICATION', 'REOPENED', 'CLOSED')),
    instructions            TEXT,
    diagnosis_snapshot      JSONB NOT NULL,         -- diagnóstico copiado al crear la OT
    actions                 TEXT,
    components              TEXT,
    observations            TEXT,
    reopen_count            SMALLINT NOT NULL DEFAULT 0,
    verification            JSONB,                  -- {"started_at","evaluations","result","reason"}
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at              TIMESTAMPTZ,
    completed_at            TIMESTAMPTZ,
    closed_at               TIMESTAMPTZ
);
CREATE UNIQUE INDEX work_orders_one_open_idx ON work_orders (alert_id) WHERE status <> 'CLOSED';

-- Ejecuciones de simulación (UC-6.1 postcondición) y KPIs (FR 6.2)
CREATE TABLE simulation_runs (
    id                   BIGSERIAL PRIMARY KEY,
    scenario             TEXT NOT NULL,
    asset_id             TEXT NOT NULL REFERENCES assets(id),
    sensor_id            TEXT,
    ramp_s               REAL NOT NULL,
    injected_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    first_alert_at       TIMESTAMPTZ,              -- latencia de detección = first_alert_at - injected_at
    diagnosed_mode       TEXT,
    diagnosis_correct    BOOLEAN,
    alarm_limit_at       TIMESTAMPTZ               -- antelación = alarm_limit_at - first_alert_at
);
```

---

## Anexo C — Despliegue


### `docker-compose.yml`

```yaml
services:
  mosquitto:
    image: eclipse-mosquitto:2.0.18
    ports: ["1883:1883"]
    volumes:
      - ./config/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro

  db:
    image: timescale/timescaledb:latest-pg16
    environment:
      POSTGRES_USER: piris
      POSTGRES_PASSWORD: piris
      POSTGRES_DB: piris
    ports: ["5432:5432"]
    volumes:
      - ./db/init:/docker-entrypoint-initdb.d:ro
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U piris -d piris"]
      interval: 3s
      retries: 20

  simulator:
    build: ./simulator
    depends_on: [mosquitto]
    environment:
      MQTT_HOST: mosquitto
      PLANT_CONFIG: /app/config/plant_config.yaml
    volumes:
      - ./config:/app/config:ro
      - ./data:/app/data

  backend:
    build: ./backend
    depends_on:
      mosquitto: {condition: service_started}
      db: {condition: service_healthy}
    environment:
      MQTT_HOST: mosquitto
      DATABASE_URL: postgresql://piris:piris@db:5432/piris
      PLANT_CONFIG: /app/config/plant_config.yaml
      KNOWLEDGE_BASE: /app/config/knowledge_base.yaml
      MODELS_DIR: /app/models
    ports: ["8000:8000"]
    volumes:
      - ./config:/app/config:ro
      - ./models:/app/models
      - ./data:/app/data

volumes:
  pgdata: {}
```

### `config/mosquitto.conf`

```text
listener 1883
allow_anonymous true
```

### `simulator/Dockerfile`

```dockerfile
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY sim ./sim
CMD ["python", "-m", "sim.main"]
```

### `simulator/requirements.txt`

```text
paho-mqtt==2.1.0
pyyaml==6.0.3
```

### `backend/Dockerfile`

```dockerfile
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### `backend/requirements.txt`

```text
fastapi==0.162.0
uvicorn[standard]==0.54.0
aiomqtt==2.5.1
asyncpg==0.32.0
pydantic==2.13.5
pyyaml==6.0.3
numpy==2.5.3
scikit-learn==1.9.1
joblib==1.6.0
pgmpy==1.1.2
networkx==3.7
pytest==8.*
```

---

## Anexo D — Simulador


### `simulator/sim/model.py`

```python
"""Modelo de planta del simulador PIRIS (1 paso = 1 segundo).

- Cada sensor = valor nominal + efectos de fallo + acoplamientos + ruido gaussiano.
- Acoplamiento bomba -> CNC: menos caudal => sube la temperatura del refrigerante (con inercia térmica).
- Los fallos mecánicos tienen una severidad s(t) que crece de 0 a 1 en `ramp_s` segundos.
- Los fallos de sensor/comunicación alteran SOLO lo publicado, no el estado físico.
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
            v = float(s["nominal"])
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
            q_ratio = vals[f"{pump}-flow"] / self.sensors[f"{pump}-flow"][1]["nominal"]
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
            out[sid] = None if v is None else round(v, 3)
        self.t += 1.0
        return out


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)
```

### `simulator/sim/main.py`

```python
"""Simulador PIRIS: publica telemetría por MQTT (1 Hz) y obedece comandos en `sim/control`.

Topics publicados:
  plant/<area>/<asset_id>/<variable>   payload: TelemetryMessage (JSON)
  sim/status (retained)                payload: {"active_faults": [...], "t": ...}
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
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_start()

    next_tick = time.monotonic()
    while True:
        status_changed = False
        while not commands.empty():
            cmd = commands.get()
            try:
                if cmd["action"] == "inject":
                    model.inject(cmd["scenario"], cmd["asset_id"], cmd.get("sensor_id"), float(cmd.get("ramp_s", 240)))
                elif cmd["action"] == "repair":
                    model.repair(cmd["asset_id"])
                elif cmd["action"] == "reset":
                    model.reset()
                log.info("Comando aplicado: %s", cmd)
                status_changed = True
            except (KeyError, ValueError) as exc:
                log.warning("Comando rechazado %s: %s", cmd, exc)

        ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        for sensor_id, value in model.step().items():
            if value is None:
                continue                                   # COMM_LOSS: el sensor no publica
            asset_id, s = model.sensors[sensor_id]
            payload = {"asset_id": asset_id, "sensor_id": sensor_id, "variable": s["variable"],
                       "ts": ts, "value": value, "unit": s["unit"]}
            client.publish(f"plant/{areas[asset_id]}/{asset_id}/{s['variable']}", json.dumps(payload), qos=0)

        if status_changed or int(model.t) % 10 == 0:
            faults = [{"scenario": f.scenario, "asset_id": f.asset_id, "sensor_id": f.sensor_id,
                       "severity": round(f.severity(model.t), 2)} for f in model.faults]
            client.publish("sim/status", json.dumps({"online": True, "t": model.t, "active_faults": faults}),
                           qos=1, retain=True)

        next_tick += 1.0
        time.sleep(max(0.0, next_tick - time.monotonic()))


if __name__ == "__main__":
    main()
```

### `simulator/sim/generate.py`

```python
"""Genera datos de operación NORMAL (sin MQTT, sin esperar) para entrenar los modelos.

Uso: python -m sim.generate --seconds 3600 --seed 1 --out data/normal.csv
"""
from __future__ import annotations

import argparse
import csv

from sim.model import PlantModel, load_config


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/plant_config.yaml")
    ap.add_argument("--seconds", type=int, default=3600)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="data/normal.csv")
    args = ap.parse_args()

    model = PlantModel(load_config(args.config), seed=args.seed)
    sensor_ids = list(model.sensors)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["t", *sensor_ids])
        for _ in range(args.seconds):
            t = model.t
            row = model.step()
            w.writerow([t, *[row[s] for s in sensor_ids]])
    print(f"{args.seconds} filas x {len(sensor_ids)} sensores -> {args.out}")


if __name__ == "__main__":
    main()
```

---

## Anexo E — Backend: núcleo y esqueleto

`quality.py`, `detection.py`, `diagnosis.py` y `scoring.py` son definitivos. `twin.py` y `main.py` son el esqueleto de integración: los comentarios `# HOOK` marcan dónde enganchar `alerts.py`, `workorders.py` y `db.py`.

### `backend/app/quality.py`

```python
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
```

### `backend/app/detection.py`

```python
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
```

### `backend/app/diagnosis.py`

```python
"""Diagnóstico prescriptivo (FR 3.2) con una red bayesiana por tipo de activo (pgmpy).

Estructura: FailureMode -> {variable_1, ..., variable_n}   (cada variable con estados LOW/NORMAL/HIGH)
- P(FailureMode) proporcional a la Ocurrencia (O) de la tabla FMEA.
- P(variable | modo) = p_expected si el estado es el esperado, p_other en otro caso; uniforme si el modo
  no define síntoma para esa variable (p.ej. *_UNKNOWN).
"""
from __future__ import annotations

from pgmpy.factors.discrete import TabularCPD
from pgmpy.inference import VariableElimination
from pgmpy.models import DiscreteBayesianNetwork

STATES = ["LOW", "NORMAL", "HIGH"]


class Diagnoser:
    def __init__(self, asset_type: str, variables: list[str], kb: dict):
        self.modes = [m for m in kb["failure_modes"]
                      if m["asset_type"] == asset_type and m["category"] == "MECHANICAL"]
        self.by_code = {m["code"]: m for m in self.modes}
        self.variables = variables
        self.min_conf = kb["symptom_model"]["min_confidence"]
        p_exp, p_oth = kb["symptom_model"]["p_expected"], kb["symptom_model"]["p_other"]
        codes = [m["code"] for m in self.modes]

        net = DiscreteBayesianNetwork([("FailureMode", v) for v in variables])
        total_o = sum(m["O"] for m in self.modes)
        prior = TabularCPD("FailureMode", len(codes), [[m["O"] / total_o] for m in self.modes],
                           state_names={"FailureMode": codes})
        cpds = [prior]
        for v in variables:
            cols = []
            for m in self.modes:
                expected = m.get("symptoms", {}).get(v)
                cols.append([1 / 3] * 3 if expected is None else
                            [p_exp if s == expected else p_oth for s in STATES])
            values = [[cols[j][i] for j in range(len(codes))] for i in range(3)]   # filas = estados
            cpds.append(TabularCPD(v, 3, values, evidence=["FailureMode"], evidence_card=[len(codes)],
                                   state_names={v: STATES, "FailureMode": codes}))
        net.add_cpds(*cpds)
        net.check_model()
        self.infer = VariableElimination(net)

    def diagnose(self, symptoms: dict[str, str]) -> dict:
        """symptoms: variable -> LOW/NORMAL/HIGH (solo variables de sensores válidos)."""
        evidence = {v: s for v, s in symptoms.items() if v in self.variables}
        post = self.infer.query(["FailureMode"], evidence=evidence, show_progress=False)
        ranked = sorted(zip(post.state_names["FailureMode"], post.values), key=lambda x: -x[1])
        candidates = [{"code": c, "name": self.by_code[c]["name"], "probability": round(float(p), 3)}
                      for c, p in ranked[:3]]
        top_code, top_p = ranked[0]
        identified = bool(top_p >= self.min_conf and not top_code.endswith("_UNKNOWN"))
        mode = self.by_code[top_code] if identified else next(m for m in self.modes if m["code"].endswith("_UNKNOWN"))
        return {
            "identified": identified,
            "failure_mode": mode["code"],
            "name": mode["name"],
            "confidence": round(float(top_p), 3),
            "candidates": candidates,
            "action": mode["action"],
            "specialty": mode["specialty"],
            "S": mode["S"], "O": mode["O"], "D": mode["D"],
            "evidence": evidence,
        }
```

### `backend/app/scoring.py`

```python
"""Priorización de alertas (FR 3.1).

score = RPN * (C / 5) * impact_factor * (2 - HI)
  RPN           = S * O * D del modo de fallo diagnosticado (tabla FMEA)            [1..1000]
  C / 5         = criticidad del activo normalizada                                   (0.2..1]
  impact_factor = 1 + 0.25 * sum(C_j / 5) para los activos aguas abajo (NetworkX)    [1..]
  (2 - HI)      = urgencia por degradación actual (HI=1 -> x1, HI=0 -> x2)          [1..2]
"""
from __future__ import annotations

import networkx as nx


def build_graph(config: dict) -> nx.DiGraph:
    g = nx.DiGraph()
    for a in config["assets"]:
        g.add_node(a["id"], criticality=a["criticality"])
    for d in config["dependencies"]:
        g.add_edge(d["source"], d["target"], kind=d["kind"])
    return g


def downstream(g: nx.DiGraph, asset_id: str) -> list[str]:
    return sorted(nx.descendants(g, asset_id))


def upstream(g: nx.DiGraph, asset_id: str) -> list[str]:
    return sorted(nx.ancestors(g, asset_id))


def priority(S: int, O: int, D: int, asset_id: str, g: nx.DiGraph, hi: float, thresholds: dict) -> dict:
    rpn = S * O * D
    crit = g.nodes[asset_id]["criticality"]
    affected = downstream(g, asset_id)
    impact = 1 + 0.25 * sum(g.nodes[a]["criticality"] / 5 for a in affected)
    score = rpn * (crit / 5) * impact * (2 - hi)
    level = "CRITICAL" if score >= thresholds["CRITICAL"] else "WARNING" if score >= thresholds["WARNING"] else "INFO"
    return {"rpn": rpn, "S": S, "O": O, "D": D, "criticality": crit, "affected_assets": affected,
            "impact_factor": round(impact, 2), "hi": hi, "score": round(score, 1), "priority": level}
```

### `backend/app/twin.py`

```python
"""Gemelo digital en memoria: último valor, calidad, ventanas, detectores y estado de cada activo."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict

import joblib
import numpy as np

from app.detection import AssetDetector, AssetEvaluation
from app.quality import SensorQuality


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
        models = {t: joblib.load(f"{models_dir}/{t}.joblib") for t in {a["type"] for a in cfg["assets"]}}
        self.detectors = {aid: AssetDetector(aid, {s["variable"]: s for s in a["sensors"]}, models[a["type"]], self.tm)
                          for aid, a in self.assets.items()}
        self.state = {aid: "HEALTHY" for aid in self.assets}   # HEALTHY|WARNING|CRITICAL|OFFLINE|MAINTENANCE
        self.in_maintenance: set[str] = set()                   # lo gestiona el servicio de órdenes de trabajo
        self.last_eval: dict[str, AssetEvaluation] = {}

    # ---------- ingesta (cada mensaje MQTT) ----------
    def on_measurement(self, msg: dict) -> list[dict]:
        sid, v, now = msg["sensor_id"], float(msg["value"]), time.monotonic()
        if sid not in self.quality:
            return []
        self.latest[sid] = {"value": v, "ts": msg["ts"]}
        q = self.quality[sid]
        events = [{"sensor_id": sid, "asset_id": msg["asset_id"], "kind": k, "code": c, "value": v}
                  for k, c in q.on_value(now, v)]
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
            if ev.status == "SUSPENDED":
                ev.state = self.state[aid] if self.state[aid] != "OFFLINE" else "HEALTHY"
        if aid in self.in_maintenance:
            ev.state = "MAINTENANCE"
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
                "dependencies": self.cfg["dependencies"]}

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
```

### `backend/app/main.py`

```python
"""Backend PIRIS (esqueleto de integración): MQTT -> gemelo -> evaluación -> WebSocket/REST.

Arranque: uvicorn app.main:app --host 0.0.0.0 --port 8000
Los módulos de alertas (alerts.py) y órdenes de trabajo (workorders.py) se enganchan en los puntos marcados con HOOK.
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
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.twin import PlantTwin

log = logging.getLogger("piris")
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
CONFIG_PATH = os.getenv("PLANT_CONFIG", "config/plant_config.yaml")
MODELS_DIR = os.getenv("MODELS_DIR", "models")


class WSHub:
    """Difunde eventos JSON a todos los navegadores conectados."""
    def __init__(self):
        self.clients: set[WebSocket] = set()

    async def broadcast(self, event: dict):
        data = json.dumps(event, default=str)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                self.clients.discard(ws)


async def mqtt_loop(app: FastAPI):
    twin, hub = app.state.twin, app.state.hub
    while True:                                           # reconexión automática
        try:
            async with aiomqtt.Client(MQTT_HOST, MQTT_PORT, identifier="piris-backend") as client:
                app.state.mqtt = client
                await client.subscribe("plant/#")
                await client.subscribe("sim/status")
                log.info("Suscrito a plant/# y sim/status")
                async for message in client.messages:
                    payload = json.loads(message.payload)
                    if message.topic.matches("sim/status"):
                        app.state.sim_status = payload
                        await hub.broadcast({"type": "sim_status", **payload})
                        continue
                    for ev in twin.on_measurement(payload):
                        await hub.broadcast({"type": "sensor_quality", **ev})
                        # HOOK: alerts.on_quality_event(ev)  -> alertas SENSOR (crear/cerrar)
                    # HOOK: telemetry_writer.add(payload)  -> inserción por lotes en TimescaleDB
        except aiomqtt.MqttError as exc:
            app.state.mqtt = None
            log.warning("MQTT desconectado (%s); reintento en 3 s", exc)
            await asyncio.sleep(3)


async def periodic_loop(app: FastAPI):
    twin, hub, tm = app.state.twin, app.state.hub, app.state.twin.tm
    tick = 0
    while True:
        await asyncio.sleep(1)
        tick += 1
        for ev in twin.check_timeouts():
            await hub.broadcast({"type": "sensor_quality", **ev})
            # HOOK: alerts.on_quality_event(ev)  -> alertas COMMUNICATION
        snap = twin.snapshot()
        await hub.broadcast({"type": "telemetry", "sensors": snap["sensors"]})
        if tick % tm["eval_period_s"] == 0:
            evaluations = [twin.evaluate(aid) for aid in twin.assets]
            # HOOK: for ev in evaluations: alerts.on_evaluation(ev)      -> alertas MECHANICAL
            # HOOK: workorders.on_evaluation(ev)                          -> verificación post-reparación
            await hub.broadcast({"type": "asset_state",
                                 "assets": [{"asset_id": e.asset_id, "state": twin.state[e.asset_id], **asdict(e)}
                                            for e in evaluations]})


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO)
    cfg = yaml.safe_load(open(CONFIG_PATH, encoding="utf-8"))
    app.state.twin, app.state.hub = PlantTwin(cfg, MODELS_DIR), WSHub()
    app.state.mqtt, app.state.sim_status = None, {}
    # HOOK: await db.connect(); await seed.upsert_config(cfg)
    tasks = [asyncio.create_task(mqtt_loop(app)), asyncio.create_task(periodic_loop(app))]
    yield
    for t in tasks:
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await t


app = FastAPI(title="PIRIS demo API", lifespan=lifespan)


@app.get("/api/v1/plant/layout")
async def plant_layout():
    return app.state.twin.layout()


@app.get("/api/v1/assets/state")
async def assets_state():
    return app.state.twin.snapshot()


class InjectRequest(BaseModel):
    scenario: str
    asset_id: str
    sensor_id: str | None = None
    ramp_s: float = 240


@app.post("/api/v1/simulation/inject", status_code=202)
async def sim_inject(req: InjectRequest):
    return await _sim_command({"action": "inject", **req.model_dump()})


@app.post("/api/v1/simulation/repair/{asset_id}", status_code=202)
async def sim_repair(asset_id: str):
    return await _sim_command({"action": "repair", "asset_id": asset_id})


async def _sim_command(cmd: dict):
    if app.state.mqtt is None:
        raise HTTPException(503, "MQTT no disponible")
    await app.state.mqtt.publish("sim/control", json.dumps(cmd), qos=1)
    # HOOK: registrar t_inyección para el KPI de latencia de detección (FR 6.2)
    return {"sent": cmd}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    app.state.hub.clients.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "snapshot", **app.state.twin.snapshot()}, default=str))
        while True:
            await ws.receive_text()          # el cliente no necesita enviar nada; mantiene viva la conexión
    except WebSocketDisconnect:
        app.state.hub.clients.discard(ws)
```

### `backend/app/training/train.py`

```python
"""Entrena un Isolation Forest por tipo de activo con datos normales del simulador.

Uso: python -m app.training.train --data data/normal.csv --out models
Genera models/PUMP.joblib y models/CNC.joblib (objetos AssetTypeModel con su umbral).
Las ventanas se construyen EXACTAMENTE igual que en ejecución: últimos `window_s` valores cada `eval_period_s`.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
import yaml

from app.detection import train_model, window_features


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/plant_config.yaml")
    ap.add_argument("--data", default="data/normal.csv")
    ap.add_argument("--out", default="models")
    args = ap.parse_args()

    cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
    tm = cfg["timing"]
    with open(args.data, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    X = defaultdict(list)
    variables_by_type = {}
    for a in cfg["assets"]:
        variables = [s["variable"] for s in a["sensors"]]
        variables_by_type[a["type"]] = variables
        series = {v: np.array([float(r[f'{a["id"]}-{v}']) for r in rows]) for v in variables}
        for end in range(tm["window_s"], len(rows) + 1, tm["eval_period_s"]):
            window = {v: series[v][end - tm["window_s"]:end] for v in variables}
            X[a["type"]].append(window_features(window, variables))

    Path(args.out).mkdir(parents=True, exist_ok=True)
    for asset_type, feats in X.items():
        m = train_model(np.array(feats), variables_by_type[asset_type])
        joblib.dump(m, Path(args.out) / f"{asset_type}.joblib")
        print(f"{asset_type}: {len(feats)} ventanas, umbral={m.threshold:.4f}")


if __name__ == "__main__":
    main()
```

---

## Anexo F — Pruebas

`test_core.py`: desde `backend/`, ejecutar `python -m pytest -q`. `replay.py`: desde la raíz, ejecutar `python tools/replay.py all` (necesita las dependencias del backend y del simulador).

### `backend/tests/test_core.py`

```python
"""Tests unitarios del núcleo. Ejecutar desde backend/:  PLANT_CONFIG=../config/plant_config.yaml python -m pytest -q"""
import os

import numpy as np
import pytest
import yaml

from app.detection import AssetDetector, AssetTypeModel, deviation, symptom
from app.diagnosis import Diagnoser
from app.quality import SensorQuality
from app.scoring import build_graph, downstream, priority

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
CFG = yaml.safe_load(open(os.path.join(ROOT, "config/plant_config.yaml"), encoding="utf-8"))
KB = yaml.safe_load(open(os.path.join(ROOT, "config/knowledge_base.yaml"), encoding="utf-8"))
TM = CFG["timing"]
PUMP = {s["variable"]: s for s in CFG["assets"][0]["sensors"]}
CNC = {s["variable"]: s for s in CFG["assets"][1]["sensors"]}


# ---------------- calidad de dato ----------------
def test_out_of_range_is_immediate():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    assert q.on_value(0, -5.0) == [("FAULT", "SENSOR_OUT_OF_RANGE")]
    assert q.status == "SUSPECT"


def test_stuck_after_10_identical_values():
    q = SensorQuality("P-01-pressure", PUMP["pressure"])
    events = [e for t in range(10) for e in q.on_value(t, 4.0)]
    assert events == [("FAULT", "SENSOR_STUCK")]


def test_erratic_after_3_jumps_in_30s():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    values = [120, 160, 120, 160]                # 3 saltos de 40 > max_step 15
    events = [e for t, v in enumerate(values) for e in q.on_value(t, v)]
    assert ("FAULT", "SENSOR_ERRATIC") in events


def test_timeout_and_restore():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    q.on_value(0, 120.0)
    assert q.check_timeout(5.0, 5) == []          # justo en el límite: aún OK
    assert q.check_timeout(5.1, 5) == [("FAULT", "COMM_LOSS")]
    assert q.on_value(6, 120.5) == [("RESTORED", "COMM_LOSS")]


def test_suspect_recovers_after_30s_without_incidents():
    q = SensorQuality("P-01-flow", PUMP["flow"])
    q.on_value(0, -1.0)
    rng = np.random.default_rng(0)
    events = [e for t in range(1, 32) for e in q.on_value(t, 120 + rng.normal(0, 1.5))]
    assert ("RESTORED", "SENSOR_OUT_OF_RANGE") in events and q.status == "OK"


# ---------------- desviación, síntomas, HI ----------------
def test_deviation_sign_and_limits():
    assert deviation(120, PUMP["flow"]) == 0
    assert deviation(80, PUMP["flow"]) == pytest.approx(-1.0)      # límite bajo
    assert deviation(150, PUMP["flow"]) == pytest.approx(1.0)      # límite alto
    assert deviation(1.0, PUMP["vibration"]) == 0                  # sin límite bajo -> 0
    assert symptom(0.12, 0.10) == "HIGH" and symptom(-0.12, 0.10) == "LOW" and symptom(0.05, 0.10) == "NORMAL"


class _FakeModel(AssetTypeModel):
    """Modelo falso: anómalo si la media del primer feature se aleja del nominal."""
    def __init__(self, variables, nominal):
        super().__init__(variables, None, 0.5)
        self.nominal = nominal

    def score(self, x):
        return 1.0 if abs(x[0] - self.nominal) > 1 else 0.0


def _window(flow):
    return {v: np.full(30, flow if v == "flow" else PUMP[v]["nominal"]) for v in PUMP}


def test_persistence_and_clear():
    det = AssetDetector("P-01", PUMP, _FakeModel(list(PUMP), 120), TM)
    states = [det.evaluate(t * 5, _window(110), False).confirmed for t in range(3)]
    assert states == [False, False, True]          # 3 evaluaciones seguidas -> confirmada
    cleared = [det.evaluate(100 + t * 5, _window(120), False).confirmed for t in range(6)]
    assert cleared[-1] is False and cleared[-2] is True   # 6 normales -> despejada


def test_eta_linear_trend():
    det = AssetDetector("P-01", PUMP, _FakeModel(list(PUMP), 120), TM)
    ev = None
    for k in range(18):                             # caudal baja 0.4 l/min/s -> |d| sube 0.01/s
        t = k * 5
        ev = det.evaluate(t, _window(118 - 0.4 * t), False)
    # |d| actual = (2 + 0.4*85)/40 = 0.9 ; pendiente 0.01/s -> ETA = 10 s
    assert ev.eta_variable == "flow" and ev.eta_s == pytest.approx(10, abs=0.5)
    assert ev.state == "CRITICAL"


# ---------------- diagnóstico ----------------
@pytest.mark.parametrize("asset_type,variables", [("PUMP", list(PUMP)), ("CNC", list(CNC))])
def test_each_mode_pattern_is_identified(asset_type, variables):
    dg = Diagnoser(asset_type, variables, KB)
    for mode in dg.modes:
        if mode["code"].endswith("_UNKNOWN"):
            continue
        res = dg.diagnose(mode["symptoms"])
        assert res["failure_mode"] == mode["code"], (mode["code"], res["candidates"])
        assert res["confidence"] >= KB["symptom_model"]["min_confidence"]


def test_all_normal_is_not_identified():
    dg = Diagnoser("PUMP", list(PUMP), KB)
    res = dg.diagnose({v: "NORMAL" for v in PUMP})
    assert res["identified"] is False and res["failure_mode"] == "PUMP_UNKNOWN"


# ---------------- priorización ----------------
def test_priority_examples():
    g = build_graph(CFG)
    assert downstream(g, "P-01") == ["CNC-01", "CNC-02", "CNC-03"]
    p = priority(8, 4, 4, "P-01", g, hi=1.0, thresholds=CFG["priority_thresholds"])
    assert p["impact_factor"] == 1.6 and p["score"] == pytest.approx(204.8) and p["priority"] == "CRITICAL"
    p = priority(6, 6, 3, "CNC-03", g, hi=1.0, thresholds=CFG["priority_thresholds"])
    assert p["score"] == pytest.approx(64.8) and p["priority"] == "WARNING"
    p = priority(6, 6, 3, "CNC-01", g, hi=0.5, thresholds=CFG["priority_thresholds"])
    assert p["score"] == pytest.approx(162.0) and p["priority"] == "CRITICAL"
```

### `tools/replay.py`

```python
"""Test de aceptación offline: reproduce el pipeline de la demo (sin MQTT ni BD) en tiempo simulado.

Uso (desde la raíz del repo):  python tools/replay.py all
                               python tools/replay.py PUMP_IMPELLER_WEAR CNC_TOOL_WEAR
Entrena con 60 min normales, comprueba falsos positivos en otros 60 min y ejecuta los escenarios.
"""
from __future__ import annotations

import sys
from collections import deque

import numpy as np
import yaml

import os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "backend"), os.path.join(ROOT, "simulator")]

from app.detection import AssetDetector, train_model, window_features   # noqa: E402
from app.diagnosis import Diagnoser                                      # noqa: E402
from app.quality import SensorQuality                                    # noqa: E402
from app.scoring import build_graph, priority, upstream                  # noqa: E402
from sim.model import PlantModel, load_config                            # noqa: E402

CFG = load_config(os.path.join(ROOT, "config/plant_config.yaml"))
KB = yaml.safe_load(open(os.path.join(ROOT, "config/knowledge_base.yaml"), encoding="utf-8"))
TM = CFG["timing"]
G = build_graph(CFG)
ASSETS = {a["id"]: a for a in CFG["assets"]}
VARS = {a["id"]: [s["variable"] for s in a["sensors"]] for a in CFG["assets"]}
TYPES = {"PUMP": VARS["P-01"], "CNC": VARS["CNC-01"]}


def collect_windows(model: PlantModel, seconds: int):
    """Genera datos normales y devuelve features por tipo de activo."""
    buf = {sid: deque(maxlen=TM["window_s"]) for sid in model.sensors}
    X = {"PUMP": [], "CNC": []}
    for k in range(seconds):
        for sid, v in model.step().items():
            buf[sid].append(v)
        if k >= TM["window_s"] and k % TM["eval_period_s"] == 0:
            for aid, a in ASSETS.items():
                w = {var: np.array(buf[f"{aid}-{var}"]) for var in VARS[aid]}
                X[a["type"]].append(window_features(w, VARS[aid]))
    return {t: np.array(x) for t, x in X.items()}


class Pipeline:
    def __init__(self, models, seed):
        self.sim = PlantModel(CFG, seed=seed)
        self.quality = {}
        for sid, (aid, s) in self.sim.sensors.items():
            self.quality[sid] = SensorQuality(sid, s)
        self.buf = {sid: deque(maxlen=TM["window_s"]) for sid in self.sim.sensors}
        self.det = {aid: AssetDetector(aid, {s["variable"]: s for s in a["sensors"]}, models[a["type"]], TM)
                    for aid, a in ASSETS.items()}
        self.diag = {t: Diagnoser(t, v, KB) for t, v in TYPES.items()}
        self.state = {aid: "HEALTHY" for aid in ASSETS}
        self.alerts = {}      # asset_id -> alert dict (solo una alerta mecánica activa por activo)
        self.log = []

    def emit(self, t, msg):
        self.log.append((t, msg))

    def tick(self):
        t = self.sim.t
        for sid, v in self.sim.step().items():
            if v is None:
                continue
            for kind, code in self.quality[sid].on_value(t, v):
                self.emit(t, f"[CALIDAD] {sid}: {kind} {code}")
            if self.quality[sid].status == "OK":
                self.buf[sid].append(v)
        for sid, q in self.quality.items():
            for kind, code in q.check_timeout(t, TM["sensor_timeout_s"]):
                self.emit(t, f"[CALIDAD] {sid}: {kind} {code}")
        if int(t) % TM["eval_period_s"] == 0 and t >= TM["window_s"]:
            for aid in ASSETS:
                self.evaluate(t, aid)

    def evaluate(self, t, aid):
        sids = [f"{aid}-{v}" for v in VARS[aid]]
        statuses = [self.quality[s].status for s in sids]
        if self.state[aid] == "OFFLINE" and not all(s == "OFFLINE" for s in statuses):
            self.det[aid].reset()
        if all(s == "OFFLINE" for s in statuses):
            new_state = "OFFLINE"
            ev = None
        else:
            suspended = any(s != "OK" for s in statuses) or any(len(self.buf[s]) < TM["window_s"] // 2 for s in sids)
            w = {v: np.array(self.buf[f"{aid}-{v}"]) for v in VARS[aid]}
            ev = self.det[aid].evaluate(t, w, suspended)
            new_state = ev.state if ev.status == "OK" else self.state[aid]
        if new_state != self.state[aid]:
            extra = ""
            if ev and ev.status == "OK":
                extra = f" HI={ev.hi:.2f} ETA={None if ev.eta_s is None else round(ev.eta_s)}s ({ev.eta_variable})"
            self.emit(t, f"[ESTADO] {aid}: {self.state[aid]} -> {new_state}{extra}")
            self.state[aid] = new_state
        if ev and ev.status == "OK" and ev.confirmed:
            self.update_alert(t, aid, ev)

    def update_alert(self, t, aid, ev):
        a_type = ASSETS[aid]["type"]
        symptoms = {v: d["symptom"] for v, d in ev.deviations.items()}
        dg = self.diag[a_type].diagnose(symptoms)
        pr = priority(dg["S"], dg["O"], dg["D"], aid, G, ev.hi, CFG["priority_thresholds"])
        parent = None
        if dg["failure_mode"] in ("CNC_INSUFFICIENT_COOLING", "CNC_UNKNOWN"):
            parent = next((u for u in upstream(G, aid) if u in self.alerts), None)
        key = (dg["failure_mode"], pr["priority"], parent)
        old = self.alerts.get(aid)
        if old is None or old["key"] != key:
            cands = ", ".join(f'{c["code"]}={c["probability"]}' for c in dg["candidates"])
            self.emit(t, f"[ALERTA {'NUEVA' if old is None else 'ACTUALIZADA'}] {aid} {pr['priority']} score={pr['score']} "
                         f"RPN={pr['rpn']} impact={pr['impact_factor']} | diag={dg['failure_mode']} "
                         f"(conf {dg['confidence']}) [{cands}] | síntomas={symptoms}"
                         + (f" | SECUNDARIA de {parent}" if parent else "")
                         + (f" | ETA {round(ev.eta_s)}s {ev.eta_variable}" if ev.eta_s is not None else ""))
        self.alerts[aid] = {"key": key}


def run_scenario(models, name, scenario, asset, sensor=None, ramp=240, pre=60, dur=420, seed=7, repair_at=None):
    p = Pipeline(models, seed)
    for _ in range(pre):
        p.tick()
    p.sim.inject(scenario, asset, sensor, ramp)
    p.emit(p.sim.t, f">>> INYECCIÓN {scenario} en {asset}{'/' + sensor if sensor else ''} (rampa {ramp}s)")
    for k in range(dur):
        if repair_at is not None and k == repair_at:
            p.sim.repair(asset)
            p.emit(p.sim.t, f">>> REPARACIÓN {asset}")
        p.tick()
    print(f"\n===== {name} =====")
    for t, msg in p.log:
        print(f"t={int(t - pre):+5d}s  {msg}")


if __name__ == "__main__":
    data = collect_windows(PlantModel(CFG, seed=1), 3600)
    models = {t: train_model(X, TYPES[t]) for t, X in data.items()}
    print({t: (X.shape, round(models[t].threshold, 4)) for t, X in data.items()})

    # Falsos positivos: 60 min de operación normal con otra semilla
    p = Pipeline(models, seed=99)
    for _ in range(3600):
        p.tick()
    print("Falsos positivos en 60 min normales:", [m for _, m in p.log] or "ninguno")

    which = sys.argv[1:] or ["all"]
    S = [
        ("Bomba: desgaste rodete", "PUMP_IMPELLER_WEAR", "P-01", None, 240),
        ("Bomba: rodamiento", "PUMP_BEARING_WEAR", "P-01", None, 240),
        ("Bomba: filtro obstruido", "PUMP_FILTER_CLOGGING", "P-01", None, 240),
        ("CNC-02: desgaste herramienta", "CNC_TOOL_WEAR", "CNC-02", None, 240),
        ("CNC-03: rodamiento husillo", "CNC_SPINDLE_BEARING", "CNC-03", None, 240),
        ("Sensor congelado P-01-pressure", "SENSOR_STUCK", "P-01", "P-01-pressure", 0),
        ("Sensor fuera de rango CNC-01-spindle_temp", "SENSOR_OUT_OF_RANGE", "CNC-01", "CNC-01-spindle_temp", 0),
        ("Sensor errático P-01-flow", "SENSOR_ERRATIC", "P-01", "P-01-flow", 0),
        ("Comunicación CNC-03 caída", "COMM_LOSS", "CNC-03", None, 0),
    ]
    for name, sc, asset, sensor, ramp in S:
        if "all" in which or sc in which:
            run_scenario(models, name, sc, asset, sensor, ramp,
                         dur=300 if ramp == 0 else 420, repair_at=200 if ramp == 0 else None)
```

---

## Anexo G — Frontend (base)

`App.jsx` es mínimo (plano + gráficas del activo seleccionado). Es el punto de partida de las vistas del §9.

### `frontend/package.json`

```json
{
  "name": "piris-frontend",
  "private": true,
  "version": "0.1.0",
  "type": "module",
  "scripts": { "dev": "vite", "build": "vite build", "preview": "vite preview" },
  "dependencies": {
    "echarts": "5.5.1",
    "echarts-for-react": "3.0.2",
    "react": "18.3.1",
    "react-dom": "18.3.1"
  },
  "devDependencies": {
    "@vitejs/plugin-react": "4.3.4",
    "vite": "5.4.11"
  }
}
```

### `frontend/vite.config.js`

```javascript
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// En desarrollo, Vite (puerto 5173) reenvía la API y el WebSocket al backend (puerto 8000).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://localhost:8000",
      "/ws": { target: "ws://localhost:8000", ws: true },
    },
  },
});
```

### `frontend/index.html`

```html
<!doctype html>
<html lang="es">
  <head><meta charset="UTF-8" /><meta name="viewport" content="width=device-width, initial-scale=1.0" /><title>PIRIS</title></head>
  <body><div id="root"></div><script type="module" src="/src/main.jsx"></script></body>
</html>
```

### `frontend/src/main.jsx`

```jsx
import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import { StoreProvider } from "./store.jsx";

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <StoreProvider><App /></StoreProvider>
  </React.StrictMode>
);
```

### `frontend/src/App.jsx`

```jsx
import { useState } from "react";
import { useStore } from "./store.jsx";
import PlantLayout from "./components/PlantLayout.jsx";
import TrendChart from "./components/TrendChart.jsx";

export default function App() {
  const { state } = useStore();
  const [selected, setSelected] = useState(null);
  const asset = state.layout?.assets.find((a) => a.id === selected);
  return (
    <main style={{ fontFamily: "system-ui", padding: 16 }}>
      <header>PIRIS · {state.connected ? "conectado" : "desconectado"} · DATOS SIMULADOS</header>
      <PlantLayout onSelect={setSelected} selected={selected} />
      {asset && asset.sensors.map((s) => <TrendChart key={s.id} sensor={{ ...s, asset_id: asset.id }} />)}
    </main>
  );
}
```

### `frontend/src/store.jsx`

```jsx
// Estado global de la app alimentado por REST (carga inicial) + WebSocket (actualizaciones).
import { createContext, useContext, useEffect, useReducer } from "react";

const HISTORY_POINTS = 900; // 15 min a 1 Hz por sensor para las gráficas en vivo

const initial = {
  connected: false,
  layout: null,          // GET /api/v1/plant/layout
  assets: {},            // asset_id -> {state, hi, eta_s, eta_variable, deviations, ...}
  sensors: {},           // sensor_id -> {value, ts, status, fault_code}
  history: {},           // sensor_id -> [[ts, value], ...]
  alerts: {},            // alert_id -> alert
  workOrders: {},        // wo_id -> work order
  simStatus: { online: false, active_faults: [] },
  role: "MANAGER",       // OPERATOR | MANAGER | TECHNICIAN
  technicianId: "T-01",
  toasts: [],
};

function reducer(s, a) {
  switch (a.type) {
    case "connected": return { ...s, connected: a.value };
    case "layout": return { ...s, layout: a.layout };
    case "role": return { ...s, role: a.role, technicianId: a.technicianId ?? s.technicianId };
    case "snapshot":
    case "telemetry": {
      const history = { ...s.history };
      for (const [sid, v] of Object.entries(a.sensors)) {
        if (v.value == null) continue;
        const h = history[sid] ? history[sid].slice(-HISTORY_POINTS + 1) : [];
        h.push([v.ts, v.value]);
        history[sid] = h;
      }
      const next = { ...s, sensors: a.sensors, history };
      if (a.type === "snapshot") {
        next.assets = Object.fromEntries(a.assets.map((x) => [x.asset_id, { state: x.state, ...(x.evaluation ?? {}) }]));
      }
      return next;
    }
    case "asset_state":
      return { ...s, assets: { ...s.assets, ...Object.fromEntries(a.assets.map((x) => [x.asset_id, x])) } };
    case "alert":
      return { ...s, alerts: { ...s.alerts, [a.alert.id]: a.alert } };
    case "alerts":
      return { ...s, alerts: Object.fromEntries(a.alerts.map((x) => [x.id, x])) };
    case "work_order":
      return { ...s, workOrders: { ...s.workOrders, [a.work_order.id]: a.work_order } };
    case "work_orders":
      return { ...s, workOrders: Object.fromEntries(a.work_orders.map((x) => [x.id, x])) };
    case "sim_status":
      return { ...s, simStatus: a };
    case "toast":
      return { ...s, toasts: [...s.toasts.slice(-4), { id: Date.now(), text: a.text, level: a.level }] };
    default:
      return s;
  }
}

const StoreContext = createContext(null);

export function StoreProvider({ children }) {
  const [state, dispatch] = useReducer(reducer, initial);

  useEffect(() => {
    // Carga inicial por REST
    fetch("/api/v1/plant/layout").then((r) => r.json()).then((layout) => dispatch({ type: "layout", layout }));
    fetch("/api/v1/alerts?status=open").then((r) => (r.ok ? r.json() : [])).then((alerts) => dispatch({ type: "alerts", alerts }));
    fetch("/api/v1/work-orders").then((r) => (r.ok ? r.json() : [])).then((wos) => dispatch({ type: "work_orders", work_orders: wos }));

    // WebSocket con reconexión automática
    let ws;
    let retry;
    let closed = false;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => dispatch({ type: "connected", value: true });
      ws.onclose = () => {
        dispatch({ type: "connected", value: false });
        if (!closed) retry = setTimeout(connect, 2000);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        dispatch(msg); // los eventos del backend usan el mismo "type" que el reducer
        if (msg.type === "alert" && msg.action === "created" && !msg.alert.parent_alert_id && msg.alert.priority !== "INFO") {
          dispatch({ type: "toast", level: msg.alert.priority, text: `${msg.alert.asset_id}: ${msg.alert.diagnosis?.name ?? "anomalía"}` });
        }
      };
    };
    connect();
    return () => { closed = true; clearTimeout(retry); ws?.close(); };
  }, []);

  return <StoreContext.Provider value={{ state, dispatch }}>{children}</StoreContext.Provider>;
}

export const useStore = () => useContext(StoreContext);
```

### `frontend/src/components/PlantLayout.jsx`

```jsx
// Layout 2D de la planta en SVG: activos coloreados por estado, tuberías de refrigeración y avisos de sensor.
import { useStore } from "../store.jsx";

export const STATE_COLORS = {
  HEALTHY: "#2e7d32",
  WARNING: "#f9a825",
  CRITICAL: "#c62828",
  OFFLINE: "#9e9e9e",
  MAINTENANCE: "#1565c0",
};
const STATE_LABEL = {
  HEALTHY: "Normal", WARNING: "Aviso", CRITICAL: "Crítico", OFFLINE: "Sin datos", MAINTENANCE: "Mantenimiento",
};

export default function PlantLayout({ onSelect, selected }) {
  const { state } = useStore();
  if (!state.layout) return <p>Cargando planta…</p>;
  const pos = Object.fromEntries(state.layout.assets.map((a) => [a.id, a.layout]));

  return (
    <svg viewBox="0 0 560 400" role="img" aria-label="Plano de la planta" style={{ width: "100%", maxWidth: 820 }}>
      {state.layout.dependencies.map((d) => (
        <line key={`${d.source}-${d.target}`} x1={pos[d.source].x} y1={pos[d.source].y}
              x2={pos[d.target].x} y2={pos[d.target].y} stroke="#4f83cc" strokeWidth="6" strokeLinecap="round" />
      ))}
      {state.layout.assets.map((a) => {
        const st = state.assets[a.id]?.state ?? "HEALTHY";
        const badSensors = a.sensors.filter((s) => (state.sensors[s.id]?.status ?? "OK") !== "OK").length;
        const { x, y } = a.layout;
        const isSel = selected === a.id;
        return (
          <g key={a.id} onClick={() => onSelect(a.id)} style={{ cursor: "pointer" }}>
            {a.type === "PUMP"
              ? <circle cx={x} cy={y} r="42" fill={STATE_COLORS[st]} stroke={isSel ? "#000" : "#fff"} strokeWidth="4" />
              : <rect x={x - 60} y={y - 34} width="120" height="68" rx="10" fill={STATE_COLORS[st]}
                      stroke={isSel ? "#000" : "#fff"} strokeWidth="4" />}
            <text x={x} y={y - 4} textAnchor="middle" fill="#fff" fontWeight="700" fontSize="15">{a.id}</text>
            <text x={x} y={y + 16} textAnchor="middle" fill="#fff" fontSize="12">{STATE_LABEL[st]}</text>
            {badSensors > 0 && (
              <g>
                <circle cx={x + 40} cy={y - 34} r="12" fill="#6a1b9a" />
                <text x={x + 40} y={y - 29} textAnchor="middle" fill="#fff" fontSize="13" fontWeight="700">!</text>
                <title>{badSensors} sensor(es) no fiables</title>
              </g>
            )}
          </g>
        );
      })}
    </svg>
  );
}
```

### `frontend/src/components/TrendChart.jsx`

```jsx
// Gráfica de tendencia de un sensor: histórico (REST) + valores en vivo (WebSocket) + líneas de límites.
import { useEffect, useState } from "react";
import ReactECharts from "echarts-for-react";
import { useStore } from "../store.jsx";

export default function TrendChart({ sensor }) {
  const { state } = useStore();
  const [past, setPast] = useState([]);

  useEffect(() => {
    fetch(`/api/v1/assets/${sensor.asset_id}/telemetry?variable=${sensor.variable}&minutes=15&bucket_s=5`)
      .then((r) => (r.ok ? r.json() : []))
      .then((rows) => setPast(rows.map((r) => [r.bucket, r.avg])));
  }, [sensor.id]);

  const live = state.history[sensor.id] ?? [];
  const limits = [
    sensor.alarm_low != null && { yAxis: sensor.alarm_low, name: "Alarma baja" },
    sensor.alarm_high != null && { yAxis: sensor.alarm_high, name: "Alarma alta" },
    { yAxis: sensor.nominal, name: "Nominal", lineStyle: { type: "dotted", color: "#888" } },
  ].filter(Boolean);

  const option = {
    animation: false,
    grid: { left: 48, right: 16, top: 24, bottom: 28 },
    title: { text: `${sensor.variable} (${sensor.unit})`, textStyle: { fontSize: 12 } },
    tooltip: { trigger: "axis" },
    xAxis: { type: "time" },
    yAxis: { type: "value", scale: true },
    series: [{
      type: "line", showSymbol: false, data: [...past, ...live],
      markLine: { symbol: "none", lineStyle: { color: "#c62828" }, label: { formatter: "{b}", position: "insideEndTop" }, data: limits },
    }],
  };
  return <ReactECharts option={option} style={{ height: 180 }} notMerge />;
}
```
