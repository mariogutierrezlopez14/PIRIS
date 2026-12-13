# PIRIS — Predictive Intelligence for Reliable Industrial Systems

Demostrador de monitorización y mantenimiento predictivo. Una bomba de refrigeración (P-01) alimenta a tres
fresadoras CNC. Un simulador publica 17 sensores a 1 Hz por MQTT y el backend valida los datos, detecta y predice
las anomalías, diagnostica la causa, prioriza las alertas y sigue las órdenes de trabajo hasta verificar la
reparación.

```
Simulador ──MQTT──▶ Mosquitto ──▶ Backend FastAPI ──▶ PostgreSQL + TimescaleDB
                                       │ REST /api/v1 + WebSocket /ws
                                       ▼
                                 Frontend React (nginx :8080 · Vite :5173 en desarrollo)
```

- **Detección:** un modelo PCA con los estadísticos T² de Hotelling y Q (SPE), calibrado con datos normales de
  cada activo. Cada 5 s puntúa los últimos 30 s; una anomalía se confirma con 3 evaluaciones anómalas seguidas.
- **Simulador:** valores nominales con diferencias entre unidades (±2 %), resolución de cada sensor, picos aislados
  y un 0,5 % de mensajes perdidos (sección `realism` de `config/plant_config.yaml`), más los fallos que se inyectan.

## Requisitos

- Docker con Docker Compose.
- Python 3.13 (la versión de las imágenes Docker), solo para las pruebas, las herramientas de `tools/` y la
  ejecución sin Docker.
- Node.js 18 o superior, solo para desarrollar la interfaz (la demo la sirve el contenedor `frontend`).

## Puesta en marcha

```bash
docker compose build

# 1) Datos normales + entrenamiento + verificación (la primera vez, o si cambia plant_config.yaml o el simulador)
docker compose --profile train run --rm trainer
#   -> P-01: T²+Q con 4 componentes · CNC-01..03: 3 componentes · «modelo T2QModel OK» para los 4 activos

# 2) Arrancar los 5 servicios (mosquitto, db, simulator, backend, frontend)
docker compose up -d
# -> abrir http://localhost:8080 en el navegador (valores en vivo a los ~15 s)
python tools/smoke_check.py                      # comprobación de integración (o, sin Python en el equipo:
#   docker compose run --rm -v "${PWD}/tools:/app/tools" backend python tools/smoke_check.py http://backend:8000)
```

El contenedor `frontend` compila la interfaz y la sirve con nginx, que reenvía `/api` y `/ws` al backend: no hace
falta Node para usar la demo. Para **desarrollar** la interfaz con recarga en caliente:
`cd frontend && npm install && npm run dev` → http://localhost:5173.

En la pestaña **Simulación** se inyectan fallos (por ejemplo, `PUMP_IMPELLER_WEAR` en P-01 con rampa de 120 s:
P-01 pasa a amarillo en menos de 60 s y las CNC reciben alertas secundarias) y se reparan.

## Entrenamiento

El servicio `trainer` (solo se lanza a mano, no arranca con `up`) usa la imagen del backend, para que la versión
de scikit-learn que crea los modelos sea la misma que los carga. Genera 60 min de operación normal con el
simulador (`data/normal.csv`), entrena un modelo T²+Q por activo y guarda en `models/` los ficheros
`P-01.joblib`, `CNC-01.joblib`… y `metadata.json` (fecha, versión de scikit-learn y límites). Al final comprueba
que los modelos cargan y tienen las variables de la configuración. Si faltan, el backend lo dice al arrancar.

Para comparar, `PIRIS_MODEL=iforest docker compose --profile train run --rm trainer` entrena en su lugar un
Isolation Forest por tipo de activo (`PUMP.joblib`, `CNC.joblib`). El backend carga el modelo de cada activo y,
si no existe, el de su tipo.

Al arrancar, el backend se conecta a la BD (con reintentos), vuelca los dos YAML de `config/` en las tablas de
configuración (`app/seed.py`, idempotente) y empieza a guardar la telemetría por lotes cada segundo.

## Ejecución sin Docker

```bash
python -m venv .venv && source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt -r simulator/requirements.txt
# broker: docker run -p 1883:1883 -v $PWD/config/mosquitto.conf:/mosquitto/config/mosquitto.conf eclipse-mosquitto:2.0.18
# BD (opcional): docker compose up -d db
(cd simulator && python -m sim.generate --config ../config/plant_config.yaml --out ../data/normal.csv)
(cd backend && python -m app.training.train --config ../config/plant_config.yaml --data ../data/normal.csv --out ../models)
(cd simulator && PLANT_CONFIG=../config/plant_config.yaml python -m sim.main)                 # terminal 1
(cd backend && PLANT_CONFIG=../config/plant_config.yaml KNOWLEDGE_BASE=../config/knowledge_base.yaml \
   MODELS_DIR=../models DATABASE_URL=postgresql://piris:piris@localhost:5432/piris \
   uvicorn app.main:app --reload)                                                              # terminal 2
```

Sin `DATABASE_URL` el backend arranca igual, pero sin persistencia: las rutas que necesitan la BD
(`/assets/{id}/telemetry`) devuelven 503.

## Pruebas

```bash
python tools/ci.py                                                  # tests backend + simulador + replay (~20 s)
(cd backend && python -m pytest -q)                                 # unitarias del backend
(cd backend && TEST_DATABASE_URL=postgresql://piris:piris@localhost:5432/piris python -m pytest -q)   # + BD real
(cd simulator && python -m pytest -q)                               # unitarias del simulador
python tools/replay.py all                                          # aceptación offline: 9 escenarios, 17 criterios
python tools/replay.py all -q --model iforest                       # lo mismo con el Isolation Forest
python tools/smoke_check.py                                         # con la demo arrancada
python tools/live_check.py                                          # con la demo arrancada: 9 escenarios en vivo
python tools/e2e_flow.py                                            # ciclo alerta → OT → reapertura → cierre (~4 min)
```

`replay.py` reproduce el pipeline del backend en tiempo simulado (sin MQTT ni BD): 60 min normales y los 9
escenarios de fallo. Comprueba los criterios de aceptación y sale con código 1 si alguno falla (`-q` para ver solo
el resumen). Para ejecutar `tools/ci.py` antes de cada push: `git config core.hooksPath tools/hooks`.

## Medidas y validación

```bash
python tools/measure_nfr.py                                         # requisitos no funcionales -> docs/nfr_medidos.md
python tools/measure_nfr.py --live http://localhost:8000            # + latencia en vivo (demo arrancada)
git clone --depth 1 https://github.com/waico/SKAB data/skab         # dataset SKAB (no se sube al repo)
python tools/skab_eval.py                                           # SKAB con su protocolo -> docs/skab_informe.md
python tools/validation_stats.py                                    # validación completa (~15 min) -> docs/validacion.md
```

- `skab_eval.py` evalúa el detector con datos reales de un banco de ensayo de bombas (SKAB), con el protocolo del
  propio benchmark: cada experimento se calibra con sus 400 primeras muestras y se mide F1, tasa de falsas
  alarmas (FAR) y de alarmas perdidas (MAR), comparando con su leaderboard.
- `validation_stats.py` mide en el simulador falsas alarmas (40 horas-activo), fallos detectados (50
  ejecuciones), retardo, diagnóstico y error de la previsión, y lo compara con otros modelos y parámetros.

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

## Gemelo digital 3D

La pestaña **Planta** abre por defecto el gemelo 3D (Three.js con `@react-three/fiber`). Se puede cambiar al plano 2D,
que también se usa automáticamente si el navegador no admite WebGL.

- **Escena:** sale de `plant_config.yaml`: la posición `layout: {x, y, z}` de cada activo y el bloque `scene`
  (escala en metros, cámara inicial, zonas del suelo y capas). La entrega `GET /plant/layout`.
- **Animación con datos en vivo:**
  - el rodete de la bomba gira según el caudal;
  - el refrigerante circula por las tuberías a una velocidad proporcional al caudal de P-01;
  - las máquinas vibran según su vibración medida;
  - el husillo de cada CNC gira según su corriente y se pone rojo con la temperatura.
- **Estado:** anillo en el suelo y torre de luces con los 5 colores; parpadea en CRITICAL. Los sensores no
  fiables se ven como puntos morados.
- **Interacción:** arrastrar para rotar, rueda para zoom, botón derecho para desplazar, capas (producción, auxiliar,
  tuberías, sensores, etiquetas) y clic en un activo para abrir su panel.
- **Sin red:** modelos hechos con geometrías básicas, sin descargas de modelos ni de fuentes.

## API REST (`/api/v1`)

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

Cada cambio de un KPI de simulación se difunde por el WebSocket como `{"type": "sim_run", "run": {...}}`.

## Estructura

```
backend/app/
├── main.py         arranque, bucles MQTT y periódico, WebSocket
├── api/            rutas REST: deps.py (roles, BD), assets.py, alerts.py, workorders.py, simulation.py
├── db.py           pool asyncpg, telemetría por lotes, histórico, asset_state_log, simulation_runs
├── seed.py         YAML → tablas de configuración (también: python -m app.seed)
├── twin.py         gemelo en memoria: ventanas, calidad, detectores y estado de cada activo
├── quality.py      calidad de dato (rango, congelado, errático, sin comunicación)
├── detection.py    modelos (T²+Q, Isolation Forest), indicador de salud y previsión
├── diagnosis.py    red bayesiana de diagnóstico
├── scoring.py      grafo de dependencias y prioridad de las alertas
├── alerts.py       gestor de alertas
├── workorders.py   órdenes de trabajo y verificación tras la reparación
├── simulation.py   catálogo de escenarios, validación de inyecciones, KPIs
└── training/       entrenamiento y comprobación de modelos
simulator/sim/      modelo de planta, generador de datos normales y publicador MQTT
frontend/           interfaz React (gemelo 3D, plano, alertas, OT, simulación) y su contenedor nginx
config/             planta, base de conocimiento y broker
db/init/            esquema SQL
tools/              CI, prueba de aceptación, comprobaciones en vivo, medidas y validación
```

## Demo sin red

Con internet, la víspera: `git pull`, `docker compose pull` (imágenes de mosquitto y TimescaleDB),
`docker compose build` (simulator, backend, frontend) y el entrenamiento si `models/` está vacío.
Después, **con la wifi desactivada**:

1. Abrir Docker Desktop y esperar a «Engine running».
2. `docker compose down -v` y `docker compose up -d` (**sin** `--build`: todo está ya en el portátil).
3. Abrir http://localhost:8080: en menos de 5 min tiene que verse el plano en verde y «Conectado».
4. Inyectar `PUMP_IMPELLER_WEAR` y comprobar la alerta. Reset.
