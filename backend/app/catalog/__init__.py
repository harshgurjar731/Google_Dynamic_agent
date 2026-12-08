"""The catalog: one tree of business concepts and the tags that file resources under it.

industry › domain › subdomain › process › subprocess. Agents, tools, connectors,
workflows and libraries are tagged with concepts; the tree scopes inventories and gives
the rules engine typed facts.

- ``vocab``: the closed vocabularies code branches on, and the tier prompt block;
- ``models``: schemes, concepts, annotations and cross-scheme links;
- ``store``: reads and writes, hierarchy walks and the "one tree" helpers;
- ``seed_loader``: upserts the shipped YAML at boot;
- ``match``: lexical goal-to-concept matching and the shared tokenizer;
- ``tagging``: filing resources (fast, accurate and bulk modes).

Graph views over the catalog live in ``app.ontology.graph`` and ``app.rag.unified_graph``.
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
