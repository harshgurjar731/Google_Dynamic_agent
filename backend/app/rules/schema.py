"""Additive column migrations for the rules tables (same pattern as app.rag.schema).

Never drops or retypes a column and never raises.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)

_EXPECTED = {
    "rules": {"category": "VARCHAR", "targets": "TEXT"},
    "rule_categories": {
        "scope": "VARCHAR",
        "rule_types": "TEXT",
        "default_enforcement": "VARCHAR",
        "default_applies": "VARCHAR",
    },
}


def ensure_schema() -> None:
    try:
        from app.database import engine

        if engine is None:
            return
        with engine.begin() as conn:
            for table, columns in _EXPECTED.items():
                rows = conn.execute(text(f'PRAGMA table_info("{table}")')).fetchall()
                if not rows:
                    continue
                have = {r[1] for r in rows}
                for col, ddl in columns.items():
                    if col not in have:
                        conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{col}" {ddl}'))
                        logger.info("rules schema: added %s.%s", table, col)
    except Exception as exc:
        logger.warning("rules schema migration failed: %s", exc)
