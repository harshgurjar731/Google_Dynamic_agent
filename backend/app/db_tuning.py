"""Engine keyword arguments and per-connection SQLite PRAGMAs.

One SQLite file serves many concurrent users and background runs. Without WAL,
readers block on writers and writers fail after 5 s with "database is locked";
``synchronous=NORMAL`` is crash-safe with WAL (it may lose the last transactions
on a power cut, never corrupts). ``check_same_thread=False`` is required because
sessions are used from worker threads. The pool size matches the I/O thread count
configured in ``app.core.runtime``.
"""
from __future__ import annotations

import logging

from sqlalchemy import event
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=30000",
    "PRAGMA temp_store=MEMORY",
    "PRAGMA cache_size=-16000",  # 16 MB
)


def _is_sqlite(url: object) -> bool:
    return str(url).startswith("sqlite")


def engine_kwargs(url: object) -> dict:
    """Keyword arguments for ``create_engine`` for this database URL."""
    if _is_sqlite(url):
        return {
            "connect_args": {"check_same_thread": False, "timeout": 30},
            "pool_size": 20,
            "max_overflow": 60,
            "pool_timeout": 60,
        }
    return {"pool_pre_ping": True, "pool_size": 20, "max_overflow": 40}


def _sqlite_pragmas(dbapi_conn, _record) -> None:
    cursor = dbapi_conn.cursor()
    try:
        for pragma in _PRAGMAS:
            try:
                cursor.execute(pragma)
            except Exception as exc:  # read-only or network filesystems
                logger.debug("SQLite pragma skipped (%s): %s", pragma, exc)
    finally:
        cursor.close()


def tune(engine: Engine) -> None:
    """Register the PRAGMA listener on a SQLite engine (no-op for others)."""
    if engine is None or not _is_sqlite(engine.url):
        return
    event.listen(engine, "connect", _sqlite_pragmas)
