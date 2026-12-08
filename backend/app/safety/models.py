"""The ``tool_safety_rules`` table: rules the code-writing model reads."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, Integer, String, Text

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class SafetyRule(Base):
    __tablename__ = "tool_safety_rules"

    id = Column(String, primary_key=True)  # e.g. "no_arbitrary_code"
    title = Column(String, nullable=False)
    rule = Column(Text, nullable=False)  # the text the model reads
    enabled = Column(Boolean, default=False)
    strictness = Column(String, default="standard")  # advise | standard | strict
    applies_to = Column(JSON, default=list)  # point keys
    builtin = Column(Boolean, default=False)
    sort = Column(Integer, default=100)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
