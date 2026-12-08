"""Turns a source's markdown into knowledge items, once, when the source is added.

Uses ``KNOWLEDGE_DISTILL_MODEL`` in JSON mode, chunked and concurrent. Every item is
checked against closed lists of condition attributes (template-v2 paths) and effects,
so a model cannot invent an attribute or effect the platform cannot apply. Invalid
items are dropped silently; a failed chunk is a note, not a failure.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.knowledge import store

logger = logging.getLogger(__name__)

CHUNK_CHARS = 12000
MAX_CHUNKS = 40

CONDITION_ATTRIBUTES: Dict[str, List[str]] = {
    "intervention.implementation_type": ["agent", "workflow", "agentic_workflow", "tool", "rpa", "not_ai"],
    "intervention.category": ["automation", "augmentation", "decision_support", "conversational", "analytics"],
    "execution_profile.workflow_determinism": ["fixed_steps", "variable_steps", "open_ended"],
    "execution_profile.interaction_mode": ["autonomous", "user_dialogue", "embedded_assist", "batch"],
    "execution_profile.trigger.type": ["user_request", "event", "schedule", "api_call", "document_arrival"],
    "execution_profile.task_horizon": ["single_step", "few_steps", "many_steps", "long_running", "multi_day"],
    "execution_profile.input_variability": ["fixed_schema", "semi_structured", "mixed_formats", "unstructured"],
    "execution_profile.memory_need": ["none", "session", "case", "long_term"],
    "governance.action_authority": ["read_only", "draft", "recommend", "write", "transact"],
    "governance.reversibility": ["reversible", "correctable", "financial_impact", "irreversible"],
    "governance.human_oversight.model": ["human_in_the_loop", "human_on_the_loop", "human_out_of_the_loop",
                                         "not_applicable"],
    "governance.risk.rating": ["low", "medium", "high", "critical"],
    "integrations.systems.access": ["read", "write", "read_write"],
    "data_entities.classification": ["public", "internal", "financial", "pii"],
    "requirements.task_type": ["lookup", "transformation", "analysis", "decision", "generation", "conversation",
                               "orchestration"],
    "requirements.complexity": ["simple", "moderate", "complex"],
}

EFFECT_KEYS: Dict[str, Any] = {
    "archetype.primary_type": ["task", "goal", "conversational", "none"],
    "archetype.patterns.add": ["tool_using_react", "planner_executor", "reflective", "multi_agent"],
    "archetype.patterns.remove": ["tool_using_react", "planner_executor", "reflective", "multi_agent"],
    "archetype.oversight.model": ["human_in_the_loop", "human_on_the_loop", "human_out_of_the_loop", "not_applicable"],
    "archetype.oversight.applies_to": ["every_transaction", "exceptions_only", "sample", "threshold_based"],
    "archetype.model_preference": ["platform_default", "fast", "reasoning", "vision"],
    "archetype.max_tool_rounds": "integer 1-20",
}

SYSTEM_PROMPT = """You distil a source document into short, self-contained knowledge items for a platform that designs AI agents and workflows.

There are two kinds of item:
- "guidance": how to BUILD agents and workflows well (design choices, instruction style, naming, governance, model choice, data handling, anti-patterns).
- "reference": facts about the industry itself (regulations, standards, business rules, metrics, risks, processes, definitions).

For each item return:
- kind: "guidance" or "reference"
- category: for guidance one of {guidance_categories}; for reference one of {reference_categories}
- title: at most 12 words
- body: the rule or fact itself, at most 3 sentences, written so it stands alone
- strength (guidance only): "must" or "avoid" only when the source states it categorically; otherwise "should" or "may"
- conditions (optional): when the item applies, as [{{"attribute": <path>, "op": "eq|ne|in|not_in|exists|contains", "value": ...}}] using ONLY these attributes and values:
{attributes}
- effect (optional, guidance only): what the item changes in an agent's design, using ONLY these keys and values:
{effects}
- subject: "agent", "workflow" or "both"; audience: "builder", "runtime" or "both"
- scope_hint: the business process or domain the item is about, in a few words (or "")
- page: the page number from the nearest page marker, or null; quote: the supporting sentence, at most 40 words
- confidence: "high", "medium" or "low"

Extract only what the text actually says. Do not invent conditions or effects. Skip boilerplate, tables of contents and marketing.
Return only JSON: {{"items": [ ... ]}}"""

USER_PROMPT = """Source: {title}
Excerpt {index} of {total}:

{text}"""


def _render_attributes() -> str:
    return "\n".join(f"  - {k}: {', '.join(v)}" for k, v in CONDITION_ATTRIBUTES.items())


def _render_effects() -> str:
    return "\n".join(f"  - {k}: {', '.join(v) if isinstance(v, list) else v}" for k, v in EFFECT_KEYS.items())


_SPLIT = re.compile(r"(?m)^(?=#{1,3}\s|<!-- page \d+ -->)")


def chunks(text: str, size: int = CHUNK_CHARS) -> List[str]:
    sections = [s for s in _SPLIT.split(text or "") if s.strip()]
    out: List[str] = []
    cur = ""
    for sec in sections:
        while len(sec) > size:
            if cur:
                out.append(cur)
                cur = ""
            out.append(sec[:size])
            sec = sec[size:]
        if len(cur) + len(sec) > size and cur:
            out.append(cur)
            cur = ""
        cur += sec
    if cur.strip():
        out.append(cur)
    return out


def _value_ok(attr: str, value: Any) -> bool:
    allowed = CONDITION_ATTRIBUTES[attr]
    values = value if isinstance(value, list) else [value]
    return bool(values) and all(str(v) in allowed for v in values)


def clean_item(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()[:200]
    body = str(raw.get("body") or raw.get("statement") or "").strip()[:2000]
    if not title or not body:
        return None
    kind = raw.get("kind") if raw.get("kind") in store.KINDS else "guidance"
    cat = str(raw.get("category") or "").strip().lower()
    if kind == "reference":
        cat = store.LEGACY_REFERENCE_CATEGORIES.get(cat, cat)
        if cat not in store.REFERENCE_CATEGORIES:
            return None
    elif cat not in store.GUIDANCE_CATEGORIES:
        cat = "best_practice"
    item: Dict[str, Any] = {"kind": kind, "category": cat, "title": title, "body": body}
    if kind == "guidance":
        item["strength"] = raw.get("strength") if raw.get("strength") in store.STRENGTHS else "should"
    conds = []
    for c in raw.get("conditions") or []:
        if not isinstance(c, dict):
            continue
        attr, op = c.get("attribute"), c.get("op")
        if attr not in CONDITION_ATTRIBUTES or op not in store.CONDITION_OPS:
            continue
        if op != "exists" and not _value_ok(attr, c.get("value")):
            continue
        conds.append({"attribute": attr, "op": op, **({"value": c.get("value")} if op != "exists" else {})})
    item["conditions"] = conds
    effect: Dict[str, Any] = {}
    if kind == "guidance" and isinstance(raw.get("effect"), dict):
        for k, v in raw["effect"].items():
            if k not in EFFECT_KEYS:
                continue
            if k == "archetype.max_tool_rounds":
                try:
                    n = int(v)
                except (TypeError, ValueError):
                    continue
                if 1 <= n <= 20:
                    effect[k] = n
            elif k.endswith((".add", ".remove")):
                vals = [str(x) for x in (v if isinstance(v, list) else [v]) if str(x) in EFFECT_KEYS[k]]
                if vals:
                    effect[k] = vals
            elif str(v) in EFFECT_KEYS[k]:
                effect[k] = str(v)
    item["effect"] = effect
    item["subject"] = raw.get("subject") if raw.get("subject") in store.SUBJECTS else "both"
    item["audience"] = "builder" if kind == "reference" else (
        raw.get("audience") if raw.get("audience") in store.AUDIENCES else "builder")
    item["scope_hint"] = str(raw.get("scope_hint") or "")[:200]
    try:
        item["page"] = int(raw.get("page")) if raw.get("page") not in (None, "") else None
    except (TypeError, ValueError):
        item["page"] = None
    item["quote"] = str(raw.get("quote") or "")[:300]
    item["confidence"] = raw.get("confidence") if raw.get("confidence") in ("high", "medium", "low") else "medium"
    return item


async def _one(client: Any, system: str, title: str, index: int, total: int, text: str) -> List[Dict[str, Any]]:
    from app.core.decision import LONG_TIMEOUT_MS, decide, parse_json

    raw = await decide(client, settings.KNOWLEDGE_DISTILL_MODEL, system,
                       USER_PROMPT.format(title=title or "Untitled", index=index, total=total, text=text),
                       phase="knowledge_distill", timeout_ms=LONG_TIMEOUT_MS, temperature=0.1)
    data = parse_json(raw, {}) or {}
    items = data.get("items") if isinstance(data, dict) else data
    return [c for c in (clean_item(i) for i in items or []) if c]


async def distill(client: Any, text: str, title: str = "") -> Tuple[List[Dict[str, Any]], List[str]]:
    parts = chunks(text)
    notes: List[str] = []
    if len(parts) > MAX_CHUNKS:
        notes.append(f"Only the first {MAX_CHUNKS} of {len(parts)} excerpts were distilled.")
        parts = parts[:MAX_CHUNKS]
    system = SYSTEM_PROMPT.format(guidance_categories=", ".join(store.GUIDANCE_CATEGORIES),
                                  reference_categories=", ".join(store.REFERENCE_CATEGORIES),
                                  attributes=_render_attributes(), effects=_render_effects())
    results = await asyncio.gather(*[_one(client, system, title, i + 1, len(parts), p) for i, p in enumerate(parts)],
                                   return_exceptions=True)
    items: List[Dict[str, Any]] = []
    for i, res in enumerate(results):
        if isinstance(res, BaseException):
            notes.append(f"Excerpt {i + 1} could not be distilled: {res}")
            continue
        items.extend(res)
    return items, notes


def describe_vocabulary() -> Dict[str, Any]:
    return {"conditions": CONDITION_ATTRIBUTES, "ops": list(store.CONDITION_OPS), "effects": EFFECT_KEYS,
            "strengths": list(store.STRENGTHS), "guidance_categories": list(store.GUIDANCE_CATEGORIES),
            "reference_categories": list(store.REFERENCE_CATEGORIES)}
