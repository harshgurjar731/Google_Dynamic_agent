"""Create and additively migrate the provider tables at start-up (idempotent).

Called by ``db_setup.prepare_database()`` after ``prepare_auth`` and the other
additive schemas, before the seeds and before the system agents are provisioned
(they are inserted into ``provider_agents``).
"""
from __future__ import annotations

import logging
from typing import List

from sqlalchemy import inspect, text

logger = logging.getLogger(__name__)


def _add_missing_columns(engine, table) -> List[str]:
    insp = inspect(engine)
    existing = {c["name"] for c in insp.get_columns(table.name)}
    added: List[str] = []
    for col in table.columns:
        if col.name in existing or col.primary_key:
            continue
        coltype = col.type.compile(dialect=engine.dialect)
        with engine.begin() as conn:
            conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {coltype}'))
            if col.index:
                conn.execute(
                    text(
                        f'CREATE INDEX IF NOT EXISTS ix_{table.name}_{col.name} '
                        f'ON "{table.name}" ("{col.name}")'
                    )
                )
        added.append(col.name)
    return added


def ensure_provider_schema() -> List[str]:
    """Create missing provider tables, add missing columns, register scoping.

    Returns the names of the tables created by this call.
    """
    from app.auth import scoping
    from app.database import Base, engine
    from app.providers import models

    if engine is None:
        raise RuntimeError("database engine is not available")
    try:
        tables = [m.__table__ for m in models.SCOPED_MODELS]
        before = set(inspect(engine).get_table_names())
        Base.metadata.create_all(bind=engine, tables=tables)
        created = [t.name for t in tables if t.name not in before]
        for t in tables:
            if t.name in before:
                added = _add_missing_columns(engine, t)
                if added:
                    logger.info("provider schema: added %s.%s", t.name, ", ".join(added))
        scoping.register(*models.SCOPED_MODELS)
        if created:
            logger.info("provider schema: created %s", ", ".join(created))
        return created
    except Exception:
        logger.exception("provider schema migration failed")
        raise
