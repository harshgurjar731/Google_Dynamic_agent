"""SQLAlchemy engine and session for the Tool Service, table creation and lightweight
SQLite column migrations, purpose normalisation and the version backfill.

Before versioning, several rows could share a name and which one ran depended on
query order; ``_backfill_versions`` fixes that deterministically and idempotently.
"""
from __future__ import annotations

import logging
import os
from collections import defaultdict

from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./tools.db")

_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=_connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

_PURPOSES = ("tool", "activity")


def _migrate_add_column(table: str, column: str, coltype: str) -> None:
    """Probe with SELECT; ALTER TABLE when the column is missing."""
    with engine.connect() as conn:
        try:
            conn.execute(text(f"SELECT {column} FROM {table} LIMIT 1"))
            return
        except Exception:
            conn.rollback()
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}"))
        logger.info("tool-service schema: added %s.%s", table, column)


def _normalize_purpose_values() -> None:
    try:
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE tools SET purpose='tool' WHERE purpose IS NULL OR purpose NOT IN ('tool','activity')")
            )
    except Exception as exc:
        logger.warning("purpose normalisation skipped: %s", exc)


def _backfill_versions() -> None:
    """Renumber duplicate versions 1..n per name and fix the active flag."""
    try:
        with engine.begin() as conn:
            rows = conn.execute(
                text("SELECT id, name, version_no, is_active, status FROM tools ORDER BY created_at, id")
            ).fetchall()
            by_name = defaultdict(list)
            for r in rows:
                by_name[r.name].append(r)
            for name, versions in by_name.items():
                nos = [v.version_no for v in versions]
                if len(set(nos)) != len(nos) or any(n is None for n in nos):
                    for i, v in enumerate(versions, start=1):
                        if v.version_no != i:
                            conn.execute(text("UPDATE tools SET version_no=:n WHERE id=:id"), {"n": i, "id": v.id})
                active = [v for v in versions if v.is_active]
                approved = [v for v in versions if v.status == "approved"]
                if not active and approved:
                    conn.execute(text("UPDATE tools SET is_active=1 WHERE id=:id"), {"id": approved[-1].id})
                elif len(active) > 1:
                    keep = active[-1].id
                    for v in active[:-1]:
                        conn.execute(text("UPDATE tools SET is_active=0 WHERE id=:id"), {"id": v.id})
                    conn.execute(text("UPDATE tools SET is_active=1 WHERE id=:id"), {"id": keep})
    except Exception as exc:
        logger.warning("version backfill skipped: %s", exc)


def init_db() -> None:
    from app import models  # noqa: F401  (registers the tables)

    Base.metadata.create_all(bind=engine)
    _migrate_add_column("tools", "mcp_published", "BOOLEAN DEFAULT 0")
    _migrate_add_column("tools", "mcp_server_name", "VARCHAR")
    _migrate_add_column("tools", "purpose", "VARCHAR DEFAULT 'tool'")
    _normalize_purpose_values()
    _migrate_add_column("tools", "version_no", "INTEGER DEFAULT 1")
    _migrate_add_column("tools", "is_active", "BOOLEAN DEFAULT 0")
    _migrate_add_column("tools", "kind", "VARCHAR DEFAULT 'pure'")
    _migrate_add_column("tools", "side_effects", "VARCHAR DEFAULT 'none'")
    _migrate_add_column("tools", "output_schema_json", "TEXT")
    _migrate_add_column("tools", "spec_json", "TEXT")
    _migrate_add_column("tools", "test_plan_json", "TEXT")
    _migrate_add_column("tools", "report_json", "TEXT")
    _migrate_add_column("tools", "review_required", "BOOLEAN DEFAULT 0")
    _backfill_versions()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
