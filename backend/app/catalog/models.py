"""SKOS-lite catalog tables.

Schemes, concepts with readable dotted ids and a parent hierarchy, annotation
triples (subject, predicate, concept), cross-scheme concept links and the legacy
``industry_knowledge`` table. Dotted ids end up in prompts and logs where they
mean something to a human; the hierarchy is still walked through ``parent_id``.
Concept links never take part in the parent walk.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ConceptScheme(Base):
    __tablename__ = "ontology_schemes"

    id = Column(String, primary_key=True)  # e.g. "domain"
    label = Column(String, nullable=False)
    description = Column(Text, default="")
    created_at = Column(DateTime, default=_now)


class Concept(Base):
    __tablename__ = "ontology_concepts"

    id = Column(String, primary_key=True)  # e.g. "domain.lending.mortgage"
    scheme_id = Column(String, ForeignKey("ontology_schemes.id"), index=True, nullable=False)
    parent_id = Column(String, index=True, nullable=True)
    label = Column(String, nullable=False)
    definition = Column(Text, default="")
    synonyms = Column(JSON, default=list)
    created_at = Column(DateTime, default=_now)


class KnowledgeEntry(Base):
    """Legacy; rows are copied into ``knowledge_items`` by knowledge.store.ensure_schema."""

    __tablename__ = "industry_knowledge"
    __table_args__ = (
        UniqueConstraint("concept_id", "title", name="uq_knowledge_entry"),
        Index("ix_industry_knowledge_concept_kind", "concept_id", "kind"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    concept_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    title = Column(String, nullable=False)
    body = Column(Text, default="")
    tags = Column(JSON, default=list)
    as_of = Column(String, nullable=True)
    source = Column(String, default="seed")  # seed | user | llm
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class Annotation(Base):
    __tablename__ = "ontology_annotations"
    __table_args__ = (
        UniqueConstraint("subject_type", "subject_id", "predicate", "concept_id", name="uq_annotation_triple"),
        Index("ix_annotation_subject", "subject_type", "subject_id"),
        Index("ix_annotation_lookup", "predicate", "concept_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    subject_type = Column(String, nullable=False)
    subject_id = Column(String, nullable=False)  # bare string, no FK
    predicate = Column(String, nullable=False)
    concept_id = Column(String, nullable=False)
    source = Column(String, default="user")  # seed | user | inferred | llm | derived
    created_at = Column(DateTime, default=_now)


class ConceptLink(Base):
    __tablename__ = "ontology_concept_links"
    __table_args__ = (
        UniqueConstraint("source_concept_id", "predicate", "target_concept_id", name="uq_concept_link"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_concept_id = Column(String, index=True, nullable=False)
    predicate = Column(String, nullable=False)  # e.g. part_of_domain
    target_concept_id = Column(String, index=True, nullable=False)
    source = Column(String, default="seed")
    created_at = Column(DateTime, default=_now)
