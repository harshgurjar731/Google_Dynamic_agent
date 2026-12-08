"""Background run tables: one row per run and the append-only event log the UI replays.

``interrupted`` is terminal (a pipeline cannot resume mid-layer). Consecutive text
chunks are stored merged under the seq of the last chunk.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Column, DateTime, Index, Integer, String, Text

from app.database import Base

RUN_STATUSES = ("running", "completed", "failed", "cancelled", "interrupted")
TERMINAL_STATUSES = frozenset(s for s in RUN_STATUSES if s != "running")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PipelineRunRecord(Base):
    __tablename__ = "pipeline_runs"

    id = Column(String, primary_key=True, default=lambda: uuid.uuid4().hex)
    workspace_id = Column(String, index=True)
    kind = Column(String, nullable=False)  # workflow_plan | agent | tool_synthesis | activity_synthesis | …
    title = Column(String, default="")
    status = Column(String, default="running", index=True)
    request = Column(JSON, nullable=True)
    result = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    layers_total = Column(Integer, default=0)
    layers_done = Column(Integer, default=0)
    current_label = Column(String, default="")
    note = Column(Text, default="")
    last_seq = Column(Integer, default=0)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
    finished_at = Column(DateTime, nullable=True)


class PipelineRunEvent(Base):
    __tablename__ = "pipeline_run_events"
    __table_args__ = (Index("ix_pipeline_run_events_run_seq", "run_id", "seq"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String, nullable=False)
    seq = Column(Integer, nullable=False)
    event = Column(String, nullable=False)
    data = Column(JSON, nullable=True)  # the SSE payload
    at = Column(BigInteger, nullable=False)  # Unix ms
