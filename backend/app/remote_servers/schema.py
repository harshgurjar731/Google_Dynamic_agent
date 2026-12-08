"""Additive SQLite column migration for ``remote_servers``.

``create_all()`` never adds columns to an existing table, so the newer columns are
added here and legacy rows (all tool-code endpoints) are backfilled. The backfill
runs on every start; it only touches NULLs.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

from app.database import SessionLocal

logger = logging.getLogger(__name__)

_EXPECTED = {
    "purpose": "VARCHAR",
    "provider": "VARCHAR",
    "config": "TEXT",
    "secrets": "TEXT",
    "last_status": "VARCHAR",
    "last_check": "TEXT",
    "last_checked_at": "DATETIME",
    "updated_at": "DATETIME",
}


def ensure_schema() -> None:
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        rows = db.execute(text("PRAGMA table_info(remote_servers)")).fetchall()
        if not rows:
            return
        have = {r[1] for r in rows}
        for col, ddl in _EXPECTED.items():
            if col not in have:
                db.execute(text(f"ALTER TABLE remote_servers ADD COLUMN {col} {ddl}"))
                logger.info("remote_servers schema: added %s", col)
        db.execute(text("UPDATE remote_servers SET purpose = 'tool' WHERE purpose IS NULL"))
        db.execute(text("UPDATE remote_servers SET provider = 'mcp_code_endpoint' WHERE provider IS NULL"))
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Could not migrate remote_servers schema: %s", exc)
    finally:
        db.close()
