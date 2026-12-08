"""The Tool Service's two tables.

``tools`` holds one row per version of a synthesised tool or activity.
``(name, version_no)`` is meant to be unique and at most one approved row per name
is ``is_active`` (the version ``/execute/{name}`` runs); a workflow can pin
``name@version_no``. There is no database constraint for this; the code enforces
it. The row ``id`` stays the handle for approve, reject, update and delete, which
is why versions live in this table.

``synthesis_jobs`` holds asynchronous synthesis requests.
"""
from __future__ import annotations

import datetime as _dt

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from app.database import Base


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


class ToolRecord(Base):
    __tablename__ = "tools"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, index=True, nullable=False)
    hash = Column(String, unique=True, nullable=False)
    version = Column(String, default="1.0.0")
    schema_json = Column(Text, nullable=False)
    source_code = Column(Text, nullable=False)
    module_path = Column(String, nullable=True)
    status = Column(String, default="pending_approval")  # pending_approval | approved | rejected
    sandbox_output = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_now)
    mcp_published = Column(Boolean, default=False)
    mcp_server_name = Column(String, nullable=True)
    purpose = Column(String, default="tool")  # tool | activity
    version_no = Column(Integer, default=1)
    is_active = Column(Boolean, default=False)
    kind = Column(String, default="pure")  # pure | http
    side_effects = Column(String, default="none")  # none | read-only | write | delete
    output_schema_json = Column(Text, nullable=True)
    spec_json = Column(Text, nullable=True)  # the full SynthesisSpec
    test_plan_json = Column(Text, nullable=True)
    report_json = Column(Text, nullable=True)  # per-case results, attempts, model, review decision
    review_required = Column(Boolean, default=False)


class SynthesisJob(Base):
    __tablename__ = "synthesis_jobs"

    id = Column(String, primary_key=True)
    spec_hash = Column(String, index=True)
    name = Column(String, nullable=False)
    purpose = Column(String, default="tool")
    # queued | running | approved | pending_approval | failed | spec_invalid | interrupted
    status = Column(String, default="queued")
    spec_json = Column(Text, nullable=True)
    result_json = Column(Text, nullable=True)
    events_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
