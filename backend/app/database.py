"""SQLAlchemy engine, session factory and declarative ``Base`` for the backend database.

Every ORM model and raw-SQL store uses these. There is no migration tool: additive
column migrations live in each package's ``schema.py`` / ``ensure_schema()``.
"""
from __future__ import annotations

import logging

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)

Base = declarative_base()

# Imported after Base exists to avoid import-order problems.
from app.db_tuning import engine_kwargs, tune  # noqa: E402

try:
    engine = create_engine(settings.DATABASE_URL, **engine_kwargs(settings.DATABASE_URL))
    tune(engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    logger.info("Database engine ready (%s)", settings.DATABASE_URL.split(":", 1)[0])
except Exception as exc:  # callers handle engine is None; health reports the DB as down
    logger.error("Could not create the database engine: %s", exc)
    engine = None
    SessionLocal = None


def create_tables() -> None:
    """Create every table whose model module has been imported (see db_setup)."""
    if engine is not None:
        Base.metadata.create_all(bind=engine)


def get_db():
    """FastAPI dependency: a short-lived session, closed afterwards."""
    if SessionLocal is None:
        yield None
        return
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
