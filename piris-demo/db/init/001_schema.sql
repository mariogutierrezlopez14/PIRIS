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
