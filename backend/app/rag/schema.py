"""Additive, idempotent column migrations for the RAG tables.

``create_all()`` never adds columns and the project has no migration tool. Added
columns must be nullable or have a default (SQLite cannot add a NOT NULL column to
a table with rows). Never drops or retypes a column. A failure never stops boot.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)

_EXPECTED = {
    "rag_documents": {
        "mime_type": "VARCHAR",
        "error": "TEXT",
        "char_count": "INTEGER DEFAULT 0",
        "chunk_count": "INTEGER DEFAULT 0",
        "rules": "TEXT",
        "trace_id": "VARCHAR",
        "ontology_version": "INTEGER",
    },
    "rag_library_ontology": {
        "summary": "TEXT",
        "prompt": "TEXT",
        "source_document_ids": "TEXT",
        "model": "VARCHAR",
        "approved_at": "DATETIME",
    },
    "rag_extraction_drafts": {
        "entity_count": "INTEGER DEFAULT 0",
        "relation_count": "INTEGER DEFAULT 0",
        "model": "VARCHAR",
        "rules": "TEXT",
    },
    "rag_events": {
        "parent_id": "VARCHAR",
        "meta": "TEXT",
        "seq": "INTEGER DEFAULT 0",
        "ended_at": "DATETIME",
        "duration_ms": "INTEGER",
    },
    "rag_system_agents": {
        "name": "VARCHAR",
        "model": "VARCHAR",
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
                    continue  # table does not exist yet; create_all makes it
                have = {r[1] for r in rows}
                for col, ddl in columns.items():
                    if col not in have:
                        conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{col}" {ddl}'))
                        logger.info("rag schema: added %s.%s", table, col)
    except Exception as exc:
        logger.warning("rag schema migration failed: %s", exc)
