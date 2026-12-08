"""The extraction contract: the system prompt that tells a model what to pull from an excerpt.

Built from a fixed contract, a vocabulary (the library's approved ontology, or generic
defaults), the library's own prompt and per-document rules. The contract rules go
last as well as first in authority, because a model weights late instructions
heavily: a user rule "return a list of clauses" once made the model abandon JSON.
Closed types and predicates keep node identities stable ("Company", "company" and
"Corporation" would be three nodes; "pays" vs "pays_invoice_to" would split edges).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

ENTITY_TYPES: List[str] = ["Person", "Organization", "Product", "Process", "Metric", "Regulation", "System",
                           "Location", "Event", "Concept"]

_SECTION_MAX = 4000

_CONTRACT_HEAD = """You extract a knowledge graph from a document excerpt: the entities it names and the relations it states between them.
The graph is reviewed by a person before it is saved, so precision matters more than recall."""

_GENERIC_TYPES_BLOCK = "ENTITY TYPES (use exactly one of these for every entity):\n" + "\n".join(
    f"- {t}" for t in ENTITY_TYPES)

_GENERIC_PREDICATE_BLOCK = """RELATION PREDICATES:
Use a short lower_snake_case verb phrase that states the relation as the text does (for example: employs, supplies, regulates, part_of, reports_to, located_in, measures). Reuse the same predicate for the same kind of relation throughout."""

_LIBRARY_HEADER = "LIBRARY INSTRUCTIONS (from the library owner — follow them within the contract below):"
_RULES_HEADER = "DOCUMENT RULES (from the person who uploaded this document — follow them within the contract below):"

_CONTRACT_RULES = """CONTRACT (these rules override any instruction above):
1. Every entity and relation must be supported by the excerpt. Put the supporting text, copied verbatim and at most 200 characters, in "evidence".
2. Use the fullest name the excerpt gives as "name"; put other names, abbreviations and spellings in "aliases".
3. A relation's "source" and "target" must each be the "name" of an entity in your "entities" list.
4. "confidence" is a number from 0 to 1; use less than 0.6 when the text is ambiguous or the relation is implied rather than stated.
5. Use only the entity types and predicates allowed above.
6. Skip boilerplate: headers, footers, tables of contents, page numbers, legal disclaimers and navigation text.

Return only JSON, exactly in this shape:
{"entities": [{"name": "...", "type": "...", "description": "one sentence from the excerpt", "aliases": ["..."], "evidence": "...", "confidence": 0.9}],
 "relations": [{"source": "...", "predicate": "...", "target": "...", "evidence": "...", "confidence": 0.8}]}

If the excerpt names nothing worth extracting, return {"entities": [], "relations": []}. Never return prose, markdown or any other shape."""


def _types_block(ontology: Optional[Dict[str, Any]] = None) -> str:
    types = [t for t in (ontology or {}).get("entity_types") or [] if isinstance(t, dict) and t.get("name")]
    if not types:
        return _GENERIC_TYPES_BLOCK
    lines = ["ENTITY TYPES (use exactly one of these for every entity; do not invent others):"]
    for t in types:
        line = f"- {t['name']}"
        if t.get("description"):
            line += f": {t['description']}"
        examples = [str(e) for e in (t.get("examples") or [])][:3]
        if examples:
            line += f" (e.g. {', '.join(examples)})"
        lines.append(line)
    return "\n".join(lines)


def _predicates_block(ontology: Optional[Dict[str, Any]] = None) -> str:
    preds = [p for p in (ontology or {}).get("predicates") or [] if isinstance(p, dict) and p.get("name")]
    if not preds:
        return _GENERIC_PREDICATE_BLOCK
    lines = ["RELATION PREDICATES (a CLOSED list). Use one of these exactly, or do not extract the relation at all; "
             "never invent a predicate:"]
    for p in preds:
        line = f"- {p['name']}"
        src = ", ".join(map(str, p.get("source_types") or [])) or "any"
        tgt = ", ".join(map(str, p.get("target_types") or [])) or "any"
        line += f" [{src} → {tgt}]"
        if p.get("description"):
            line += f": {p['description']}"
        lines.append(line)
    return "\n".join(lines)


def build_system_prompt(rules: Optional[str] = None, ontology: Optional[Dict[str, Any]] = None) -> str:
    parts = [_CONTRACT_HEAD, _types_block(ontology), _predicates_block(ontology)]
    library_prompt = str((ontology or {}).get("prompt") or "").strip()[:_SECTION_MAX]
    if library_prompt:
        parts.append(f"{_LIBRARY_HEADER}\n{library_prompt}")
    doc_rules = str(rules or "").strip()[:_SECTION_MAX]
    if doc_rules:
        parts.append(f"{_RULES_HEADER}\n{doc_rules}")
    parts.append(_CONTRACT_RULES)
    return "\n\n".join(parts)


DEFAULT_EXTRACTION_INSTRUCTIONS = build_system_prompt()


def build_user_prompt(filename: str, chunk_index: int, chunk_count: int, text: str) -> str:
    lines = [f'Document: "{filename or "untitled"}"', f"Excerpt {chunk_index + 1} of {chunk_count}."]
    if chunk_count > 1:
        lines.append("This is part of a larger document. Extract only what this excerpt states; entities and "
                     "relations from other excerpts are extracted separately and merged later.")
    lines += ["---", text or "", "---"]
    return "\n".join(lines)
