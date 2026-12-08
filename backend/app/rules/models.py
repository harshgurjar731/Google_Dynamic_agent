"""Rules tables: configured rules, user-defined categories, per-agent assignments and
the rule event log.

A workflow's rule selection lives on its definition (``WorkflowDefinition.rules``);
agents live in the agent registry, so their selection needs ``rule_assignments``.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, Index, Integer, String, Text, UniqueConstraint

from app.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Rule(Base):
    __tablename__ = "rules"

    id = Column(String, primary_key=True)  # slug, e.g. "agent.read_only_database"
    scope = Column(String, index=True, nullable=False)  # agent | workflow
    type = Column(String, nullable=False)  # a RULE_TYPES key
    name = Column(String, nullable=False)
    description = Column(Text, default="")
    params = Column(JSON, default=dict)
    enforcement = Column(String, default="block")  # block | warn | fix
    always_on = Column(Boolean, default=False)
    enabled = Column(Boolean, default=True)
    source = Column(String, default="user")  # recommended | user
    category = Column(String, nullable=True)
    targets = Column(JSON, nullable=True)  # agent ids or workflow names
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)


class RuleCategory(Base):
    __tablename__ = "rule_categories"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(Text, default="")
    color = Column(String, default="slate")
    icon = Column(String, default="Tag")
    scope = Column(String, nullable=True)
    rule_types = Column(JSON, default=list)
    default_enforcement = Column(String, nullable=True)
    default_applies = Column(String, default="always")  # always | ai
    created_at = Column(DateTime, default=_now)


class RuleAssignment(Base):
    __tablename__ = "rule_assignments"
    __table_args__ = (UniqueConstraint("agent_id", "rule_id", name="uq_rule_assignment"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    agent_id = Column(String, index=True, nullable=False)
    rule_id = Column(String, nullable=False)
    source = Column(String, default="user")  # ai | user
    reason = Column(Text, default="")
    created_at = Column(DateTime, default=_now)


class RuleEvent(Base):
    __tablename__ = "rule_events"
    __table_args__ = (Index("ix_rule_event_subject", "scope", "subject_id", "created_at"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_id = Column(String, nullable=True)
    rule_name = Column(String, default="")
    scope = Column(String, nullable=False)
    subject_id = Column(String, nullable=True)
    # creation | message | tool_call | answer | run | validate | step
    checkpoint = Column(String, nullable=False)
    outcome = Column(String, nullable=False)  # passed | blocked | warned | fixed | applied
    message = Column(Text, default="")
    detail = Column(JSON, nullable=True)
    conversation_id = Column(String, nullable=True)
    execution_id = Column(String, nullable=True)
    step_id = Column(String, nullable=True)
    created_at = Column(DateTime, default=_now, index=True)
