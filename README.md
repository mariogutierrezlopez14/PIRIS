# PIRIS — demo (H4)

Prototipo de **Predictive Intelligence for Reliable Industrial Systems**: una bomba de refrigeración (P-01)
alimenta a tres fresadoras CNC. Un simulador publica 17 sensores a 1 Hz por MQTT y el backend detecta,
predice, diagnostica y prioriza las anomalías. La guía completa está en `PIRIS_demo_guia_implementacion.md`.

```
Simulador ──MQTT──▶ Mosquitto ──▶ Backend FastAPI ──▶ PostgreSQL + TimescaleDB
                                       │ REST /api/v1 + WebSocket /ws
                                       ▼
                                 Frontend React (nginx :8080 · Vite :5173 en desarrollo)
```

## Puesta en marcha (Docker)

```bash
docker compose build

# 1) Datos normales + entrenamiento + verificación (la primera vez, o si cambia plant_config.yaml o el simulador)
docker compose --profile train run --rm trainer
#   -> PUMP: 715 ventanas, umbral≈0.58 · CNC: 2145 ventanas, umbral≈0.60 · «Modelos OK»

# 2) Arrancar los 5 servicios (mosquitto, db, simulator, backend, frontend)
docker compose up -d
# -> abrir http://localhost:8080 en el navegador (valores en vivo a los ~15 s)
docker compose run --rm -v "${PWD}/tools:/app/tools" backend python tools/smoke_check.py http://backend:8000
```

El contenedor `frontend` compila la interfaz y la sirve con nginx, que reenvía `/api` y `/ws` al backend:
no hace falta Node para usar la demo. Para **desarrollar** la interfaz con recarga en caliente:
`cd frontend && npm install && npm run dev` → http://localhost:5173.

## Entrenamiento (M3)

Entrenad siempre **dentro del contenedor del backend**, para que la versión de scikit-learn que crea el modelo
sea la misma que lo carga. El servicio `trainer` (solo se lanza a mano, no arranca con `up`) genera
`data/normal.csv` con el simulador, entrena y guarda en `models/` los dos modelos y `metadata.json`
(fecha, versión de scikit-learn y umbrales). Al final comprueba que los modelos cargan y tienen las variables
de la configuración (`python -m app.training.check`). Si faltan los modelos, el backend lo dice al arrancar.

Al arrancar, el backend se conecta a la BD (con reintentos), aplica el **seed** (`app/seed.py`: los dos YAML →
tablas de configuración, idempotente) y empieza a guardar la telemetría por lotes cada segundo.

## Desarrollo sin Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt -r simulator/requirements.txt
# broker: docker run -p 1883:1883 -v $PWD/config/mosquitto.conf:/mosquitto/config/mosquitto.conf eclipse-mosquitto:2.0.18
# BD (opcional): docker compose up -d db
cd simulator && PLANT_CONFIG=../config/plant_config.yaml python -m sim.main                     # terminal 1
cd backend && PLANT_CONFIG=../config/plant_config.yaml KNOWLEDGE_BASE=../config/knowledge_base.yaml \
   MODELS_DIR=../models DATABASE_URL=postgresql://piris:piris@localhost:5432/piris \
   uvicorn app.main:app --reload                                                               # terminal 2
```

Sin `DATABASE_URL` el backend arranca igual (útil para trabajar en un módulo), pero sin persistencia: las rutas
que necesitan la BD (`/assets/{id}/telemetry`) devuelven 503.

## Pruebas

```bash
python tools/ci.py                                                  # CI local: tests backend + simulador + replay (~2 min)
cd backend && python -m pytest -q                                   # unitarias del backend
TEST_DATABASE_URL=postgresql://piris:piris@localhost:5432/piris python -m pytest -q   # + test con BD real
cd simulator && python -m pytest -q                                 # unitarias del simulador
python tools/replay.py all                                          # aceptación offline (~1.5 min)
python tools/smoke_check.py                                         # con la demo arrancada
python tools/e2e_flow.py                                            # ciclo completo alerta → OT → reapertura → cierre (~4 min)
python tools/live_check.py                                          # con la demo arrancada: 9 escenarios en vivo
```

`replay.py` comprueba al final los criterios 1–5 del §10 y sale con código 1 si alguno falla (`-q` para ver solo
el resumen). Para pasar el CI antes de cada push: `git config core.hooksPath tools/hooks`.

## Medidas (M5) y SKAB (M6)

```bash
python tools/measure_nfr.py                                         # tabla de NFR -> docs/nfr_medidos.md
python tools/measure_nfr.py --live http://localhost:8000            # + latencia en vivo (demo arrancada)
git clone --depth 1 https://github.com/waico/SKAB data/skab         # dataset SKAB (no se sube al repo)
python tools/skab_eval.py                                           # precision/recall/F1 -> docs/skab_informe.md
```

## Comandos útiles

Las rutas que cambian estado exigen la cabecera de rol (`X-Role: OPERATOR|MANAGER|TECHNICIAN`;
`X-Technician-Id` si es técnico). Sin ella devuelven 403.

```bash
# inyectar un fallo, reparar, resetear (rol MANAGER)
curl -X POST localhost:8000/api/v1/simulation/inject -H 'X-Role: MANAGER' -H 'Content-Type: application/json' \
     -d '{"scenario":"PUMP_IMPELLER_WEAR","asset_id":"P-01","ramp_s":240}'
curl -X POST localhost:8000/api/v1/simulation/repair/P-01 -H 'X-Role: MANAGER'
curl -X POST localhost:8000/api/v1/simulation/reset -H 'X-Role: MANAGER'
curl localhost:8000/api/v1/simulation/runs                         # ejecuciones + KPIs

# ficha de un activo e histórico agregado
curl localhost:8000/api/v1/assets/P-01
curl 'localhost:8000/api/v1/assets/P-01/telemetry?variable=flow&minutes=15&bucket_s=5'

# tráfico MQTT y BD
docker compose exec mosquitto mosquitto_sub -t 'plant/#' -v | head
docker compose exec db psql -U piris -c "SELECT sensor_id, count(*) FROM telemetry GROUP BY 1;"
```

## Gemelo digital 3D (FR 1.1)

La pestaña **Planta** abre por defecto el gemelo 3D (Three.js con `@react-three/fiber`). Se puede cambiar al plano 2D,
que también se usa automáticamente si el navegador no admite WebGL (CU-1.1 A2).

- **Escena:** sale de `plant_config.yaml`: la posición `layout: {x, y, z}` de cada activo y el bloque `scene`
  (escala en metros, cámara inicial, zonas del suelo y capas). La entrega `GET /plant/layout`.
- **Animación con datos en vivo:**
  - el rodete de la bomba gira según el caudal;
  - el refrigerante circula por las tuberías a una velocidad proporcional al caudal de P-01;
  - las máquinas vibran según su vibración medida;
  - el husillo de cada CNC gira según su corriente y se pone rojo con la temperatura.
- **Estado (FR 1.2):** anillo en el suelo y torre de luces con los 5 colores; parpadea en CRITICAL. Los sensores no
  fiables se ven como puntos morados.
- **Interacción:** arrastrar para rotar, rueda para zoom, botón derecho para desplazar, capas (producción, auxiliar,
  tuberías, sensores, etiquetas) y clic en un activo para abrir su panel.
- **Sin red:** modelos hechos con geometrías básicas, sin descargas de modelos ni de fuentes.

## Rutas implementadas (§6.2)

| Ruta | Rol | Respuesta |
|---|---|---|
| `GET /plant/layout` | todos | activos, sensores con límites, dependencias |
| `GET /assets/state` | todos | snapshot de estados y sensores |
| `GET /assets/{id}` | todos | `config` (con `upstream`/`downstream`), `state`, `in_maintenance`, `evaluation`, `sensors`, `alerts` abiertas, `work_orders`, `state_history` |
| `GET /assets/{id}/telemetry?variable=&minutes=15&bucket_s=5` | todos | `[{"bucket","avg","min","max"}]` |
| `GET /simulation/scenarios` | todos | `{"ramp_s": {"default","min","max"}, "scenarios": [{"code","name","category","target","asset_types","assets"}]}` — `target`: `asset` (fallo mecánico), `sensor` (requiere `sensor_id`) o `asset_or_sensor` (COMM_LOSS) |
| `POST /simulation/inject` | MANAGER | 202 `{"sent", "run"}` · 400 si el escenario no aplica al activo/sensor o la rampa está fuera de 60–600 s |
| `POST /simulation/repair/{asset_id}` | MANAGER | 202 |
| `POST /simulation/reset` | MANAGER | 202 |
| `GET /simulation/runs` | todos | filas de `simulation_runs` + `detection_latency_s` y `lead_time_s` |
| `GET /alerts?status=open\|all&include_secondary=true` | todos | alertas ordenadas por `score` |
| `GET /alerts/{id}` | todos | alerta + `events` (auditoría) + `children` |
| `POST /alerts/{id}/work-orders` `{"technician_id","instructions"}` | MANAGER | 201 · 409 si ya tiene OT abierta (también `POST /work-orders` con `alert_id` en el cuerpo) |
| `GET /technicians` | todos | técnicos con su especialidad |
| `GET /work-orders?status=&technician_id=&asset_id=` · `GET /work-orders/{id}` | todos | órdenes de trabajo |
| `POST /work-orders/{id}/start` | TECHNICIAN | ASSIGNED/REOPENED → IN_PROGRESS (activo en MAINTENANCE) · 409 si no aplica |
| `POST /work-orders/{id}/save` `{"actions","components","observations"}` | TECHNICIAN | guarda el borrador |
| `POST /work-orders/{id}/complete` `{…igual…}` | TECHNICIAN | IN_PROGRESS → IN_VERIFICATION; se reinicia el detector del activo y se verifica 120 s con ≥ 10 evaluaciones válidas |

Cada cambio de un KPI se difunde por el WebSocket como `{"type": "sim_run", "run": {...}}`.

## Estructura del backend

```
backend/app/
├── main.py         lifespan, bucles MQTT y periódico, WebSocket (puntos # HOOK para alertas y OT)
├── api/            rutas REST: deps.py (roles, BD), assets.py, simulation.py
├── db.py           pool asyncpg (JSONB ↔ dict), telemetría por lotes, histórico, asset_state_log, simulation_runs
├── seed.py         YAML → tablas de configuración (también: python -m app.seed)
├── simulation.py   catálogo de escenarios, validación de inyecciones, KPIs (SimulationTracker)
├── twin.py         gemelo en memoria (+ registro de cambios de estado)
└── quality.py · detection.py · diagnosis.py · scoring.py · training/
```

## Checklist de integración diaria

1. `git pull` de `main` → `docker compose up -d --build`.
2. Smoke check (comando de arriba) → «Todo correcto».
3. Abrir http://localhost:8080: plano en verde y valores moviéndose.
4. Inyectar `PUMP_IMPELLER_WEAR` (rampa 120 s): P-01 en amarillo en < 60 s; en Simulación aparece la ejecución.
5. Reset.

### Máquina de la demo sin red (A7)

Con internet, la víspera: `git pull`, `docker compose pull` (imágenes de mosquitto y TimescaleDB),
`docker compose build` (simulator, backend, frontend) y el entrenamiento si `models/` está vacío.
Después, **con la wifi desactivada**:

1. Abrir Docker Desktop y esperar a «Engine running».
2. `docker compose down -v` y `docker compose up -d` (**sin** `--build`: todo está ya en el portátil).
3. Abrir http://localhost:8080: en menos de 5 min tiene que verse el plano en verde y «Conectado».
4. Inyectar `PUMP_IMPELLER_WEAR` y comprobar la alerta. Reset.
