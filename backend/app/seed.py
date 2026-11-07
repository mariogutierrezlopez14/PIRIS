"""Seed (§8.9): vuelca plant_config.yaml y knowledge_base.yaml en las tablas de configuración.

Idempotente: `INSERT ... ON CONFLICT DO UPDATE`, así se puede ejecutar en cada arranque del backend.
- assets, sensors, failure_modes, technicians: upsert (no se borran filas antiguas porque
  alertas, OT y telemetría pueden referenciarlas).
- dependencies y symptoms: se reemplazan por completo (nadie las referencia), así un cambio
  en el YAML que elimine una dependencia o un síntoma también se refleja.

Uso manual:  python -m app.seed   (con DATABASE_URL, PLANT_CONFIG y KNOWLEDGE_BASE en el entorno)
"""
from __future__ import annotations

import asyncio
import logging
import os

import yaml

log = logging.getLogger("piris.seed")


def load_yaml(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_rows(plant: dict, kb: dict) -> dict[str, list[tuple]]:
    """Traduce los YAML a filas. Función pura: se puede probar sin base de datos."""
    assets = [(a["id"], a["name"], a["type"], a["area"], a["category"], a["criticality"],
               float(a["layout"]["x"]), float(a["layout"]["y"])) for a in plant["assets"]]
    sensors = [(f'{a["id"]}-{s["variable"]}', a["id"], s["variable"], s["unit"], float(s["nominal"]),
                float(s["noise_sd"]), _f(s.get("alarm_low")), _f(s.get("alarm_high")),
                float(s["phys_min"]), float(s["phys_max"]), float(s["max_step"]))
               for a in plant["assets"] for s in a["sensors"]]
    dependencies = [(d["source"], d["target"], d["kind"]) for d in plant["dependencies"]]
    modes = [(m["code"], m["asset_type"], m["category"], m["name"], m["S"], m["O"], m["D"],
              m["specialty"], " ".join(m["action"].split())) for m in kb["failure_modes"]]
    symptoms = [(m["code"], var, exp) for m in kb["failure_modes"] for var, exp in (m.get("symptoms") or {}).items()]
    technicians = [(t["id"], t["name"], t["specialty"]) for t in kb["technicians"]]
    return {"assets": assets, "sensors": sensors, "dependencies": dependencies,
            "failure_modes": modes, "symptoms": symptoms, "technicians": technicians}


def _f(x):
    return None if x is None else float(x)


async def upsert_config(pool, plant: dict, kb: dict) -> dict[str, int]:
    rows = build_rows(plant, kb)
    async with pool.acquire() as con, con.transaction():
        await con.executemany(
            """INSERT INTO assets (id, name, type, area, category, criticality, x, y)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
               ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, type = EXCLUDED.type, area = EXCLUDED.area,
                   category = EXCLUDED.category, criticality = EXCLUDED.criticality, x = EXCLUDED.x, y = EXCLUDED.y""",
            rows["assets"])
        await con.executemany(
            """INSERT INTO sensors (id, asset_id, variable, unit, nominal, noise_sd, alarm_low, alarm_high,
                                    phys_min, phys_max, max_step)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
               ON CONFLICT (id) DO UPDATE SET asset_id = EXCLUDED.asset_id, variable = EXCLUDED.variable,
                   unit = EXCLUDED.unit, nominal = EXCLUDED.nominal, noise_sd = EXCLUDED.noise_sd,
                   alarm_low = EXCLUDED.alarm_low, alarm_high = EXCLUDED.alarm_high, phys_min = EXCLUDED.phys_min,
                   phys_max = EXCLUDED.phys_max, max_step = EXCLUDED.max_step""",
            rows["sensors"])
        await con.execute("DELETE FROM dependencies")
        await con.executemany("INSERT INTO dependencies (source_id, target_id, kind) VALUES ($1, $2, $3)",
                              rows["dependencies"])
        await con.executemany(
            """INSERT INTO failure_modes (code, asset_type, category, name, s, o, d, specialty, action)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
               ON CONFLICT (code) DO UPDATE SET asset_type = EXCLUDED.asset_type, category = EXCLUDED.category,
                   name = EXCLUDED.name, s = EXCLUDED.s, o = EXCLUDED.o, d = EXCLUDED.d,
                   specialty = EXCLUDED.specialty, action = EXCLUDED.action""",
            rows["failure_modes"])
        await con.execute("DELETE FROM symptoms")
        await con.executemany("INSERT INTO symptoms (mode_code, variable, expected) VALUES ($1, $2, $3)",
                              rows["symptoms"])
        await con.executemany(
            """INSERT INTO technicians (id, name, specialty) VALUES ($1, $2, $3)
               ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, specialty = EXCLUDED.specialty""",
            rows["technicians"])
    counts = {k: len(v) for k, v in rows.items()}
    log.info("Seed aplicado: %s", counts)
    return counts


async def _main():
    from app.db import Database
    logging.basicConfig(level=logging.INFO)
    db = Database(os.environ["DATABASE_URL"])
    await db.connect()
    try:
        await upsert_config(db.pool, load_yaml(os.getenv("PLANT_CONFIG", "config/plant_config.yaml")),
                            load_yaml(os.getenv("KNOWLEDGE_BASE", "config/knowledge_base.yaml")))
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(_main())
