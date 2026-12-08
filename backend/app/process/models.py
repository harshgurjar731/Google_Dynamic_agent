"""Process knowledge tables: JSON Schema templates, versioned process documents and
the shared usage log of which document element a build used.

Content is stored as JSON text in the database (not files), so it lives on the same
volume as everything else. ``stale`` marks a document that was valid once but fails
the current template.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, Text

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ProcessTemplate(Base):
    __tablename__ = "process_templates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    version = Column(Integer, default=1)
    description = Column(Text, default="")
    schema = Column(Text, nullable=False)  # JSON Schema text
    example = Column(Text, nullable=True)
    kind = Column(String, default="schema")  # schema | inferred
    concept_id = Column(String, index=True, nullable=True)  # NULL = global default
    is_default = Column(Boolean, default=False)
    builtin = Column(Boolean, default=False)
    created_at = Column(DateTime, default=_now)


class ProcessDocument(Base):
    __tablename__ = "process_documents"
    __table_args__ = (Index("ix_process_document_concept_active", "concept_id", "is_active"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    concept_id = Column(String, nullable=True)  # NULL for an unfiled upload
    version = Column(Integer, default=1)
    is_active = Column(Boolean, default=False)
    title = Column(String, default="")
    content = Column(Text, nullable=True)  # parsed JSON text
    raw = Column(Text, default="")  # exactly what was uploaded
    status = Column(String, index=True, default="invalid")  # valid | invalid | stale
    report = Column(Text, nullable=True)
    template_id = Column(Integer, nullable=True)
    template_version = Column(Integer, nullable=True)
    source = Column(String, default="upload")  # upload | ai_fixed | ai_drafted | orchestration
    filename = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class ProcessUsage(Base):
    __tablename__ = "process_usage"

    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(Integer, index=True, nullable=True)
    document_version = Column(Integer, nullable=True)
    concept_id = Column(String, nullable=True)
    subject_type = Column(String, nullable=False)  # agent | workflow
    subject_id = Column(String, nullable=True)
    subject_name = Column(String, nullable=True)
    layer = Column(String, default="")
    element = Column(String, default="")  # e.g. "stage:affordability"
    how = Column(Text, default="")
    source_type = Column(String, default="process")  # process | guidance | reference
    created_at = Column(DateTime, default=_now)
