"""Lexical free-text-to-concept matching, and the shared tokenizer.

Scopes a request to catalog domains. A phrase counts only when all of its tokens are in
the goal (a partial phrase such as "car loan" sharing "loan" once pulled mortgage
agents into vehicle finance). The hit bonus breaks ties ("Admissions" had sorted before
"mortgage"). System joins every scope but not ``domains``, so descriptions stay
truthful. Untagged resources are kept, so a half-finished backfill hides nothing.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

from app.catalog.vocab import SYSTEM_DOMAIN

GOAL_STOPWORDS: Set[str] = {
    "the", "and", "for", "with", "that", "this", "from", "into", "onto", "then", "than", "when", "what", "which",
    "who", "whom", "whose", "where", "will", "would", "should", "could", "can", "are", "was", "were", "been",
    "being", "have", "has", "had", "does", "did", "doing", "our", "your", "their", "its", "his", "her", "they",
    "them", "you", "all", "any", "each", "every", "some", "more", "most", "other", "such", "only", "own", "same",
    "too", "very", "just", "also", "not", "nor", "but", "out", "off", "over", "under", "about", "after", "before",
    "between", "through", "during", "using", "use", "via", "per", "new", "make", "create", "build", "built",
    "workflow", "workflows", "agent", "agents", "step", "steps", "process", "data", "system", "systems",
    "automate", "automated", "automation", "handle", "handles", "based", "given", "get", "set",
}
PROCESS_STOPWORDS: Set[str] = GOAL_STOPWORDS | {"processes", "please", "want", "need"}
QUESTION_STOPWORDS: Set[str] = GOAL_STOPWORDS - {"process", "data"}

_WORD = re.compile(r"[a-z0-9]+")


def tokens(text: Any, stopwords: Optional[Iterable[str]] = None) -> List[str]:
    stop = GOAL_STOPWORDS if stopwords is None else set(stopwords)
    return [w for w in _WORD.findall(str(text or "").lower()) if len(w) > 2 and w not in stop]


def _phrases(concept: Dict[str, Any]) -> List[str]:
    synonyms = [str(s) for s in concept.get("synonyms") or [] if s is not None]
    overriding = [s[1:] for s in synonyms if s.startswith("!")]
    if overriding:
        return [s for s in overriding if s.strip()]
    leaf = str(concept.get("id") or "").rsplit(".", 1)[-1].replace("_", " ")
    out = [concept.get("label") or "", leaf] + synonyms
    return [p for p in dict.fromkeys(o for o in out if o and o.strip())]


def score_concepts(goal: str, scheme_id: str = "domain",
                   concepts: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    from app.catalog import store

    words = set(tokens(goal, ()))
    if not words:
        return []
    rows = concepts if concepts is not None else store.list_concepts(scheme_id)
    scored = []
    for c in rows:
        best = 0.0
        hits = 0
        for phrase in _phrases(c):
            ptoks = tokens(phrase, ())
            if not ptoks or not all(t in words for t in ptoks):
                continue
            hits += 1
            best = max(best, 1 + 0.3 * (len(ptoks) - 1))
        if best:
            scored.append({**c, "score": round(best + 0.1 * (hits - 1), 4)})
    scored.sort(key=lambda c: (-c["score"], c["id"]))
    return scored


def match_domains(goal: str, threshold: float = 1.0, limit: int = 3) -> List[Dict[str, Any]]:
    return [c for c in score_concepts(goal, "domain") if c["score"] >= threshold
            and c["id"] != SYSTEM_DOMAIN][:limit]


def scope_for_goal(goal: str) -> Dict[str, Any]:
    from app.catalog import store

    if not store.is_seeded():
        return {"domains": [], "concepts": [], "scoped": False}
    domains = match_domains(goal)
    if not domains:
        return {"domains": [], "concepts": [], "scoped": False}
    concepts: List[str] = []
    for d in domains:
        for cid in store.descendants(d["id"]):
            if cid not in concepts:
                concepts.append(cid)
    for cid in store.descendants(SYSTEM_DOMAIN):
        if cid not in concepts:
            concepts.append(cid)
    return {"domains": [{"id": d["id"], "label": d.get("label"), "score": d["score"]} for d in domains],
            "concepts": concepts, "scoped": True}


def describe_scope(scope: Optional[Dict[str, Any]]) -> str:
    if not scope or not scope.get("scoped") or not scope.get("domains"):
        return "unscoped (no domain matched)"
    return ", ".join(d.get("label") or d.get("id") for d in scope["domains"])


def filter_subjects(subject_type: str, ids: Iterable[str], scope: Optional[Dict[str, Any]],
                    predicate: str = "serves_domain", always_include: Iterable[str] = ()) -> List[str]:
    """Keep resources annotated within the scope, unannotated resources, and ``always_include``."""
    from app.catalog import store

    ids = [str(i) for i in ids or [] if i]
    if not scope or not scope.get("scoped"):
        return ids
    allowed = set(scope.get("concepts") or [])
    keep = set(always_include or [])
    many = store.annotations_for_many(subject_type, ids)
    out = []
    for i in ids:
        tags = (many.get(i) or {}).get(str(getattr(predicate, "value", predicate))) or []
        if i in keep or not tags or any(t in allowed for t in tags):
            out.append(i)
    return out
