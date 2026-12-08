"""Knowledge tables: ``knowledge_items`` (one short reference or guidance item) and
``knowledge_sources`` (where distilled items came from).

The old ``industry_knowledge`` table is never dropped; its rows are copied across
once, keyed on ``legacy_id``. ``jurisdiction`` and ``purpose`` are added to existing
databases by ``knowledge.store._industry_migration``.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, Index, Integer, String, Text

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class KnowledgeItem(Base):
    __tablename__ = "knowledge_items"
    __table_args__ = (Index("ix_knowledge_kind_status", "kind", "status"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String, index=True, nullable=False)  # reference | guidance
    category = Column(String, index=True, default="")
    concept_id = Column(String, index=True, nullable=True)  # NULL = global
    title = Column(String, nullable=False)
    body = Column(Text, default="")
    tags = Column(Text, default="[]")
    audience = Column(String, default="builder")  # builder | runtime | both
    subject = Column(String, default="both")  # agent | workflow | both
    strength = Column(String, nullable=True)  # must | should | may | avoid
    conditions = Column(Text, default="[]")
    effect = Column(Text, default="{}")
    layers = Column(Text, default="[]")
    rationale = Column(Text, default="")
    status = Column(String, index=True, default="active")  # proposed | active | retired | conflicting
    confidence = Column(Float, default=1.0)
    origin = Column(String, default="user")  # seed | user | distilled | migrated | ai_drafted
    source_id = Column(Integer, nullable=True)
    source_ref = Column(Text, nullable=True)  # {page, quote, document_id, library_id}
    as_of = Column(String, nullable=True)
    jurisdiction = Column(String, default="global")
    embedding = Column(Text, nullable=True)
    content_hash = Column(String, index=True, nullable=True)
    legacy_id = Column(String, unique=True, nullable=True)
    used = Column(Integer, default=0)
    accepted_builds = Column(Integer, default=0)
    rolled_back_builds = Column(Integer, default=0)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class KnowledgeSource(Base):
    __tablename__ = "knowledge_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String, default="")
    source_type = Column(String, default="file")  # file | url | text | library_document
    filename = Column(String, nullable=True)
    url = Column(String, nullable=True)
    library_id = Column(String, nullable=True)
    document_id = Column(String, nullable=True)
    text = Column(Text, nullable=True)
    concept_id = Column(String, nullable=True)
    purpose = Column(String, default="guidance")  # guidance | industry
    status = Column(String, default="pending")  # pending | extracted | distilled | failed
    message = Column(Text, default="")
    item_count = Column(Integer, default=0)
    version = Column(Integer, default=1)
    extraction_seconds = Column(Float, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
