"""Persistencia (§8.9): pool asyncpg, escritor por lotes de telemetría, historial y registro de estados.

- `add_telemetry` se llama por mensaje MQTT (síncrono, solo acumula en memoria).
- `flush_telemetry` se llama cada segundo desde `periodic_loop` y vuelca el lote con COPY (rápido).
- Se guarda TODO lo recibido, incluidos valores fuera de rango (sirven para auditoría): la exclusión
  de valores no fiables afecta a la detección, no al almacenamiento.
- El pool registra un códec JSON para las columnas JSONB: al leer devuelven dict/list y al escribir
  se puede pasar un dict directamente (lo usan también alerts.py y workorders.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

import asyncpg

log = logging.getLogger("piris.db")

MAX_BUFFER_ROWS = 17 * 60          # si la BD cae, se conserva como máximo ~1 min de telemetría


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _init_connection(con: asyncpg.Connection):
    for typ in ("jsonb", "json"):
        await con.set_type_codec(typ, schema="pg_catalog",
                                 encoder=lambda v: json.dumps(v, default=str), decoder=json.loads)


def record_to_dict(r: asyncpg.Record | None) -> dict | None:
    return None if r is None else dict(r)


class Database:
    def __init__(self, dsn: str):
        self.dsn, self.pool = dsn, None
        self.buffer: list[tuple[datetime, str, float]] = []

    # ---------- conexión ----------
    async def connect(self, retries: int = 20, delay_s: float = 1.5):
        """Conecta con reintentos (la BD puede tardar unos segundos en aceptar conexiones)."""
        for attempt in range(1, retries + 1):
            try:
                self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=5, init=_init_connection)
                log.info("Conectado a PostgreSQL")
                return
            except (OSError, asyncpg.PostgresError) as exc:
                if attempt == retries:
                    raise
                log.warning("BD no disponible (%s); reintento %d/%d", exc, attempt, retries)
                await asyncio.sleep(delay_s)

    async def close(self):
        if self.pool is not None:
            await self.pool.close()

    # ---------- telemetría ----------
    def add_telemetry(self, msg: dict):
        """Por mensaje MQTT. Los mensajes mal formados se ignoran (no deben tumbar la ingesta)."""
        try:
            self.buffer.append((datetime.fromisoformat(msg["ts"]), msg["sensor_id"], float(msg["value"])))
        except (KeyError, TypeError, ValueError):
            log.debug("Mensaje de telemetría no válido: %r", msg)

    async def flush_telemetry(self) -> int:
        """Cada segundo. Devuelve el número de filas escritas."""
        if not self.buffer:
            return 0
        rows, self.buffer = self.buffer, []
        try:
            async with self.pool.acquire() as con:
                await con.copy_records_to_table("telemetry", records=rows, columns=["ts", "sensor_id", "value"])
            return len(rows)
        except (OSError, asyncpg.PostgresError) as exc:
            # Se reintenta en el siguiente ciclo, pero sin crecer sin límite si la BD sigue caída
            self.buffer = (rows + self.buffer)[-MAX_BUFFER_ROWS:]
            log.warning("No se pudo escribir la telemetría (%s); %d filas pendientes", exc, len(self.buffer))
            return 0

    async def telemetry_history(self, sensor_id: str, minutes: int = 15, bucket_s: float = 5) -> list[dict]:
        q = """SELECT time_bucket(make_interval(secs => $3), ts) AS bucket,
                      avg(value) AS avg, min(value) AS min, max(value) AS max
               FROM telemetry
               WHERE sensor_id = $1 AND ts > now() - make_interval(mins => $2)
               GROUP BY bucket ORDER BY bucket"""
        async with self.pool.acquire() as con:
            return [dict(r) for r in await con.fetch(q, sensor_id, int(minutes), float(bucket_s))]

    # ---------- estados de activo (UC-1.2, postcondición 2) ----------
    async def log_states(self, changes: list[tuple[datetime, str, str, float | None]]):
        """changes = [(ts, asset_id, state, hi)], solo los cambios de estado."""
        if not changes:
            return
        async with self.pool.acquire() as con:
            await con.executemany("INSERT INTO asset_state_log (ts, asset_id, state, hi) VALUES ($1, $2, $3, $4)",
                                  changes)

    async def state_history(self, asset_id: str, limit: int = 50) -> list[dict]:
        async with self.pool.acquire() as con:
            rows = await con.fetch("""SELECT ts, state, hi FROM asset_state_log WHERE asset_id = $1
                                      ORDER BY ts DESC LIMIT $2""", asset_id, limit)
        return [dict(r) for r in rows]

    # ---------- lecturas para GET /assets/{id} ----------
    async def open_alerts(self, asset_id: str) -> list[dict]:
        async with self.pool.acquire() as con:
            rows = await con.fetch("""SELECT * FROM alerts
                                      WHERE asset_id = $1 AND status IN ('ACTIVE', 'IN_PROGRESS')
                                      ORDER BY score DESC""", asset_id)
        return [dict(r) for r in rows]

    async def work_orders_of(self, asset_id: str, limit: int = 20) -> list[dict]:
        async with self.pool.acquire() as con:
            rows = await con.fetch("""SELECT w.*, t.name AS technician_name FROM work_orders w
                                      JOIN technicians t ON t.id = w.technician_id
                                      WHERE w.asset_id = $1 ORDER BY w.created_at DESC LIMIT $2""",
                                   asset_id, limit)
        return [dict(r) for r in rows]

    # ---------- simulation_runs (§8.10) ----------
    async def insert_run(self, scenario: str, asset_id: str, sensor_id: str | None, ramp_s: float,
                         injected_at: datetime) -> dict:
        async with self.pool.acquire() as con:
            r = await con.fetchrow("""INSERT INTO simulation_runs (scenario, asset_id, sensor_id, ramp_s, injected_at)
                                      VALUES ($1, $2, $3, $4, $5) RETURNING *""",
                                   scenario, asset_id, sensor_id, ramp_s, injected_at)
        return dict(r)

    async def update_run(self, run_id: int, fields: dict) -> dict:
        allowed = {"first_alert_at", "diagnosed_mode", "diagnosis_correct", "alarm_limit_at"}
        cols = [c for c in fields if c in allowed]
        sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(cols))
        async with self.pool.acquire() as con:
            r = await con.fetchrow(f"UPDATE simulation_runs SET {sets} WHERE id = $1 RETURNING *",
                                   run_id, *[fields[c] for c in cols])
        return dict(r)

    async def list_runs(self, limit: int = 50) -> list[dict]:
        async with self.pool.acquire() as con:
            rows = await con.fetch("SELECT * FROM simulation_runs ORDER BY injected_at DESC LIMIT $1", limit)
        return [dict(r) for r in rows]
