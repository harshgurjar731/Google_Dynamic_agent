"""SQLite tables around the Neo4j graph.

Tracked documents and their processing state, extraction drafts, versioned
per-library ontologies, per-library extraction rules, platform-owned system agents
and the processing timeline. Processing state lives here so it survives Neo4j
being down. ``seq`` orders timeline events because SQLite timestamps collide.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Index, Integer, String, Text, UniqueConstraint

from app.database import Base

DOCUMENT_STATUSES = (
    "uploaded",
    "indexing",
    "extracted",
    "extracting",
    "proposed",
    "graphed",
    "unsupported",  # the library returned no text; no OCR fallback by design
    "failed",
)
UNGRAPHED_STATUSES = tuple(s for s in DOCUMENT_STATUSES if s != "graphed")


def _now() -> datetime:
    return datetime.now(timezone.utc)


class RagDocument(Base):
    __tablename__ = "rag_documents"
    __table_args__ = (
        UniqueConstraint("library_id", "provider_doc_id", name="uq_rag_document"),
        Index("ix_rag_documents_library_status", "library_id", "status"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    library_id = Column(String, index=True, nullable=False)
    provider_doc_id = Column(String, nullable=False)  # a doc_ id
    filename = Column(String, default="")
    mime_type = Column(String, nullable=True)
    status = Column(String, default="uploaded", index=True)
    error = Column(Text, nullable=True)
    char_count = Column(Integer, default=0)
    chunk_count = Column(Integer, default=0)
    rules = Column(Text, nullable=True)
    trace_id = Column(String, nullable=True)
    ontology_version = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class ExtractionDraft(Base):
    __tablename__ = "rag_extraction_drafts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(Integer, unique=True, nullable=False)
    payload = Column(JSON, default=dict)  # {entities, relations}
    entity_count = Column(Integer, default=0)
    relation_count = Column(Integer, default=0)
    status = Column(String, default="pending")  # pending | edited | committed
    model = Column(String, nullable=True)
    rules = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class LibraryOntology(Base):
    __tablename__ = "rag_library_ontology"
    __table_args__ = (
        UniqueConstraint("library_id", "version", name="uq_library_ontology_version"),
        Index("ix_library_ontology_status", "library_id", "status"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    library_id = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    status = Column(String, default="draft")  # draft | approved | superseded
    summary = Column(Text, nullable=True)
    entity_types = Column(JSON, default=list)  # [{name, description, examples}]
    predicates = Column(JSON, default=list)  # [{name, description, source_types, target_types}]
    prompt = Column(Text, nullable=True)
    source_document_ids = Column(JSON, nullable=True)
    model = Column(String, nullable=True)
    approved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class ExtractionRule(Base):
    __tablename__ = "rag_extraction_rules"

    library_id = Column(String, primary_key=True)
    rules = Column(Text, default="")
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class SystemAgent(Base):
    __tablename__ = "rag_system_agents"

    key = Column(String, primary_key=True)  # e.g. "query_optimizer"
    agent_id = Column(String, nullable=False)
    name = Column(String, nullable=True)
    model = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class RagEvent(Base):
    __tablename__ = "rag_events"
    __table_args__ = (
        Index("ix_rag_events_trace_seq", "trace_id", "seq"),
        Index("ix_rag_events_subject_started", "subject", "started_at"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    trace_id = Column(String, nullable=False)
    parent_id = Column(String, nullable=True)
    scope = Column(String, default="ingest")  # ingest | query
    subject = Column(String, nullable=True)  # e.g. "document:12"
    stage = Column(String, nullable=False)
    status = Column(String, default="running")  # running | ok | failed | skipped
    message = Column(Text, default="")
    meta = Column(JSON, nullable=True)
    seq = Column(Integer, default=0)
    started_at = Column(DateTime, default=_now)
    ended_at = Column(DateTime, nullable=True)
    duration_ms = Column(Integer, nullable=True)
