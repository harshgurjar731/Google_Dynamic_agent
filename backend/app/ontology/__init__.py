"""Older import path for the catalog (``app.catalog``); the graph view lives in ``graph``.

Re-exports the catalog vocabulary names for older imports.
"""
from app.catalog.vocab import (  # noqa: F401
    AGENT_TIERS,
    AgentTier,
    DataClass,
    Predicate,
    Scheme,
    SubjectType,
    tier_labels,
    tier_rules_block,
)
