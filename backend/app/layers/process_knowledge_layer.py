"""Backward-compatibility alias: ``ProcessKnowledgeLayer`` now names
``KnowledgeContextLayer``, which resolves process knowledge and build guidance in one
pass (same ``pipeline`` constructor argument: "workflow" or "agent")."""
from app.layers.knowledge_context_layer import KnowledgeContextLayer as ProcessKnowledgeLayer  # noqa: F401
