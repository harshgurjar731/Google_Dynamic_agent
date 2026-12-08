"""Workflow revision proposals and saved definition versions, plus one additive migration.

``superseded`` means another revision was applied first, so this one's base no
longer exists.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Index, Integer, String, Text, text

from app.database import Base

logger = logging.getLogger(__name__)

REVISION_STATUSES = ("proposed", "needs_clarification", "applied", "discarded", "superseded", "failed")
OPEN_STATUSES = frozenset({"proposed"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


class WorkflowRevisionRecord(Base):
    __tablename__ = "workflow_revisions"

    id = Column(String, primary_key=True, default=lambda: uuid.uuid4().hex)
    workspace_id = Column(String, index=True)
    workflow_name = Column(String, index=True, nullable=False)
    status = Column(String, default="proposed", index=True)
    origin = Column(String, default="editor")  # planner | editor
    instruction = Column(Text, default="")
    focus_step_ids = Column(JSON, default=list)
    base_hash = Column(String, nullable=True)
    summary = Column(Text, default="")
    clarification = Column(Text, nullable=True)
    reasoning = Column(Text, nullable=True)
    operations = Column(JSON, nullable=True)
    notes = Column(JSON, nullable=True)
    diff = Column(JSON, nullable=True)
    validation = Column(JSON, nullable=True)
    proposed_definition = Column(JSON, nullable=True)
    trace = Column(JSON, nullable=True)
    plan = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    applied_version = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_now)
    resolved_at = Column(DateTime, nullable=True)


class WorkflowVersionRecord(Base):
    __tablename__ = "workflow_versions"
    __table_args__ = (Index("ux_workflow_versions_name_no", "workflow_name", "version_no", unique=True),)

    id = Column(String, primary_key=True, default=lambda: uuid.uuid4().hex)
    workspace_id = Column(String, index=True)
    workflow_name = Column(String, nullable=False)
    version_no = Column(Integer, nullable=False)
    definition_json = Column(Text, nullable=False)
    semantic_hash = Column(String, nullable=True)
    source = Column(String, default="builder")  # baseline | revision | builder | restore
    label = Column(String, default="")
    revision_id = Column(String, nullable=True)
    step_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=_now)


def ensure_schema() -> None:
    """Add ``workflow_revisions.plan`` to databases created before it existed."""
    try:
        from app.database import engine

        if engine is None:
            return
        with engine.begin() as conn:
            rows = conn.execute(text("PRAGMA table_info(workflow_revisions)")).fetchall()
            if rows and "plan" not in {r[1] for r in rows}:
                conn.execute(text("ALTER TABLE workflow_revisions ADD COLUMN plan TEXT"))
                logger.info("workflow_revisions schema: added plan")
    except Exception as exc:
        logger.warning("workflow_revisions schema migration failed: %s", exc)
