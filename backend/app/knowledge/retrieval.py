"""Guidance retrieval for builds, with no model call (one optional embedding).

Filters by scope and conditions, ranks lexically, by strength, by specificity and by
embedding (plus process and stage signals, capped and weighted below the goal so a
long document cannot drown out the request), builds the per-view pack and renders a
view's guidance block. An unknown condition keeps the item, marked as such; it is never
applied deterministically.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional

from app.catalog.match import QUESTION_STOPWORDS, tokens

STRENGTH_WEIGHT = {"must": 3.0, "avoid": 2.5, "should": 1.5, "may": 0.5}
STRENGTH_LABEL = {"must": "MUST", "avoid": "AVOID", "should": "SHOULD", "may": "MAY"}

_WEIGHT_DEFAULTS = {
    "GOAL": 6.0, "PROCESS": 3.5, "PROCESS_WORD": 0.4, "PROCESS_WORDS_MAX": 6,
    "STAGE": 5.0, "STAGE_WORD": 0.6, "STAGE_WORDS_MAX": 8, "CONDITION_BOOST": 3.0,
}
_WEIGHT_SETTINGS = {
    "GOAL": "GUIDANCE_GOAL_WEIGHT", "PROCESS": "GUIDANCE_PROCESS_WEIGHT", "PROCESS_WORD": "GUIDANCE_PROCESS_WORD_WEIGHT",
    "PROCESS_WORDS_MAX": "GUIDANCE_PROCESS_WORDS_MAX", "STAGE": "GUIDANCE_STAGE_WEIGHT",
    "STAGE_WORD": "GUIDANCE_STAGE_WORD_WEIGHT", "STAGE_WORDS_MAX": "GUIDANCE_STAGE_WORDS_MAX",
    "CONDITION_BOOST": "GUIDANCE_CONDITION_BOOST",
}

ALL_VIEWS = ("archetype", "decomposition", "design", "topology", "data_flow", "guardrail", "agent_rules", "revision",
             "agent_tools", "agent_connectors", "agent_libraries", "agent_identity", "agent_instructions",
             "agent_guardrail", "code")
CATEGORY_VIEWS: Dict[str, tuple] = {
    "archetype": ("archetype", "design", "decomposition"),
    "agent_design": ("archetype", "design", "agent_identity", "agent_tools", "agent_instructions"),
    "instruction_style": ("agent_instructions",),
    "workflow_pattern": ("decomposition", "design", "topology", "data_flow", "revision"),
    "tool_connector": ("design", "agent_tools", "agent_connectors", "code"),
    "governance": ("guardrail", "agent_guardrail", "agent_rules", "topology", "revision"),
    "model_choice": ("archetype", "design", "agent_identity"),
    "naming": ("design", "agent_identity"),
    "data_handling": ("data_flow", "agent_libraries", "guardrail", "agent_guardrail", "code"),
    "anti_pattern": ALL_VIEWS,
    "best_practice": ALL_VIEWS,
}


def weight(name: str) -> float:
    from app.config import settings

    try:
        return float(getattr(settings, _WEIGHT_SETTINGS[name]))
    except Exception:  # noqa: BLE001
        return float(_WEIGHT_DEFAULTS[name])


# --------------------------------------------------------------------------- facts
def facts_from(process_content: Optional[Dict[str, Any]] = None, requirements: Any = None,
               extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    facts: Dict[str, Any] = dict(process_content or {})
    if requirements is not None:
        facts["requirements"] = requirements.to_dict() if hasattr(requirements, "to_dict") else (
            requirements if isinstance(requirements, dict) else vars(requirements))
    facts.update(extra or {})
    return facts


_MISSING = object()


def get_attr(facts: Any, path: str) -> Any:
    cur: List[Any] = [facts]
    for part in path.split("."):
        nxt: List[Any] = []
        for c in cur:
            if isinstance(c, list):
                for el in c:
                    if isinstance(el, dict) and part in el:
                        nxt.append(el[part])
            elif isinstance(c, dict) and part in c:
                nxt.append(c[part])
        if not nxt:
            return _MISSING
        cur = nxt
    flat: List[Any] = []
    for c in cur:
        flat.extend(c if isinstance(c, list) else [c])
    return flat[0] if len(flat) == 1 else flat


def _low(v: Any) -> Any:
    return v.lower() if isinstance(v, str) else v


def _check(found: Any, op: str, value: Any) -> bool:
    if op == "exists":
        return found is not _MISSING and found not in (None, "", [], {})
    vals = found if isinstance(found, list) else [found]
    vals = [_low(v) for v in vals]
    if op == "eq":
        return _low(value) in vals
    if op == "ne":
        return _low(value) not in vals
    wanted = [_low(v) for v in (value if isinstance(value, list) else [value])]
    if op == "in":
        return any(v in wanted for v in vals)
    if op == "not_in":
        return not any(v in wanted for v in vals)
    if op == "contains":
        return any(any(str(w) in str(v) for v in vals) for w in wanted)
    return False


def evaluate(conditions: Iterable[Dict[str, Any]], facts: Dict[str, Any]) -> str:
    conditions = list(conditions or [])
    if not conditions:
        return "true"
    unknown = False
    for c in conditions:
        found = get_attr(facts or {}, c.get("attribute", ""))
        if found is _MISSING:
            if c.get("op") == "exists":
                return "false"
            unknown = True
            continue
        if not _check(found, c.get("op"), c.get("value")):
            return "false"
    return "unknown" if unknown else "true"


# --------------------------------------------------------------------------- scope
def scope_concepts(ids: Iterable[str]) -> List[str]:
    from app.catalog import store

    out: List[str] = []
    for cid in ids or []:
        try:
            found = store.tree_descendants(cid) + store.tree_ancestors(cid)
        except Exception:  # noqa: BLE001
            found = [cid]
        for x in found:
            if x not in out:
                out.append(x)
    return out


def scope_ids(scope: Optional[Dict[str, Any]], process_concepts: Iterable[str] = ()) -> List[str]:
    ids = [d["id"] for d in (scope or {}).get("domains") or []] if (scope or {}).get("scoped") else []
    return ids + [c for c in process_concepts or [] if c not in ids]


def _cosine(a: Optional[List[float]], b: Optional[List[float]]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# --------------------------------------------------------------------------- select
def ref(item: Dict[str, Any]) -> str:
    return f"guidance:{item['id']}"


def views_for(item: Dict[str, Any]) -> List[str]:
    own = [v for v in item.get("layers") or [] if v]
    return own or list(CATEGORY_VIEWS.get(item.get("category") or "", ALL_VIEWS))


def _fill_views(chosen: List[Dict[str, Any]], rest: List[Dict[str, Any]], view_min: int, extra: int) -> List[Dict[str, Any]]:
    added = 0
    for view in ALL_VIEWS:
        have = sum(1 for c in chosen if view in views_for(c))
        for cand in rest:
            if have >= view_min or added >= extra:
                break
            if cand in chosen or view not in views_for(cand):
                continue
            chosen.append(cand)
            have += 1
            added += 1
    return chosen


def select(goal: str, concept_ids: Optional[Iterable[str]] = None, facts: Optional[Dict[str, Any]] = None,
           subject: Optional[str] = None, item_ids: Optional[Iterable[int]] = None,
           query_vector: Optional[List[float]] = None, limit: int = 24,
           items: Optional[List[Dict[str, Any]]] = None, process_text: str = "",
           process_vector: Optional[List[float]] = None, view_min: int = 0,
           keep_vectors: bool = False) -> List[Dict[str, Any]]:
    if items is None:
        from app.knowledge import store

        items = store.list_items(kind="guidance", status="active", ids=item_ids, embedding=True,
                                 audiences=("builder", "both"))
    scope = set(scope_concepts(concept_ids or [])) if concept_ids else None
    goal_words = set(tokens(goal, QUESTION_STOPWORDS))
    proc_words = set(tokens(process_text, QUESTION_STOPWORDS)) if process_text else set()
    w_goal, w_proc, w_pw = weight("GOAL"), weight("PROCESS"), weight("PROCESS_WORD")
    pw_max, boost = int(weight("PROCESS_WORDS_MAX")), weight("CONDITION_BOOST")
    scored = []
    for it in items:
        if subject and it.get("subject") not in (subject, "both", None):
            continue
        cid = it.get("concept_id")
        if cid and scope is not None and cid not in scope:
            continue
        if cid and scope is None:
            continue
        applies = evaluate(it.get("conditions") or [], facts or {})
        if applies == "false":
            continue
        words = set(tokens(f"{it.get('title')} {it.get('body')} {' '.join(it.get('tags') or [])}", QUESTION_STOPWORDS))
        depth = 0
        if cid:
            depth = cid.count(".")
        score = STRENGTH_WEIGHT.get(it.get("strength") or "should", 1.0)
        score += len(goal_words & words)
        score += boost if applies == "true" and it.get("conditions") else 0.0
        score += 0.5 * depth
        score += w_pw * min(len(proc_words & words), pw_max)
        vec = it.get("embedding")
        score += w_goal * _cosine(query_vector, vec) + w_proc * _cosine(process_vector, vec)
        row = dict(it)
        row["score"] = round(score, 4)
        row["applies"] = applies
        if not keep_vectors:
            row.pop("embedding", None)
        scored.append(row)
    scored.sort(key=lambda r: (-r["score"], r["id"]))
    chosen = scored[:limit]
    if view_min:
        chosen = _fill_views(chosen, scored[limit:], view_min, limit // 2)
    return chosen


# --------------------------------------------------------------------------- pack
def build_pack(items: List[Dict[str, Any]], mode: str = "auto", message: str = "",
               stages: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    views: Dict[str, List[int]] = {}
    for it in items:
        for v in views_for(it):
            views.setdefault(v, []).append(it["id"])
    return {"stages": stages or [], "enabled": mode != "off", "mode": mode, "message": message, "items": items,
            "refs": {ref(i): {"id": i["id"], "title": i.get("title"), "strength": i.get("strength"),
                              "category": i.get("category"), "concept_id": i.get("concept_id"),
                              "source_id": i.get("source_id")} for i in items},
            "views": views}


def _stage_key(focus: Any) -> Optional[str]:
    if not focus:
        return None
    text = str(focus)
    return text if text.startswith("stage:") else f"stage:{text}"


def rank_for_stage(items: List[Dict[str, Any]], stage: Any) -> List[Dict[str, Any]]:
    if not stage:
        return items
    text = stage.get("text") if isinstance(stage, dict) else str(stage)
    vec = stage.get("vector") if isinstance(stage, dict) else None
    words = set(tokens(text, QUESTION_STOPWORDS))
    w_word, w_max, w_vec = weight("STAGE_WORD"), int(weight("STAGE_WORDS_MAX")), weight("STAGE")
    out = []
    for it in items:
        iw = set(tokens(f"{it.get('title')} {it.get('body')}", QUESTION_STOPWORDS))
        bonus = w_word * min(len(words & iw), w_max) + w_vec * _cosine(vec, it.get("embedding"))
        out.append({**it, "score": round(float(it.get("score") or 0) + bonus, 4)})
    out.sort(key=lambda r: (-r["score"], r["id"]))
    return out


def render(pack: Optional[Dict[str, Any]], view: str, limit: int = 6, focus: Any = None) -> str:
    if not pack or not pack.get("enabled") or not pack.get("items"):
        return ""
    ids = set(pack.get("views", {}).get(view) or [])
    items = [i for i in pack["items"] if i["id"] in ids]
    if not items:
        return ""
    key = _stage_key(focus)
    if key:
        stage = next((s for s in pack.get("stages") or [] if s.get("key") == key), None)
        items = rank_for_stage(items, stage or {"text": str(focus)})
    lines = ["## Build guidance — best practices for this decision"]
    for it in items[:limit]:
        body = " ".join(str(it.get("body") or "").split())
        if len(body) > 360:
            body = body[:359] + "…"
        tail = " (conditions not all known for this run)" if it.get("applies") == "unknown" else ""
        lines.append(f"- [{ref(it)}] {STRENGTH_LABEL.get(it.get('strength') or 'should', 'SHOULD')} — "
                     f"{it.get('title')}: {body}{tail}")
    lines.append("Follow every MUST item and never do what an AVOID item rules out; apply SHOULD items unless the "
                 "request clearly needs otherwise. In your JSON answer, list the ids of the guidance you applied as "
                 "\"guidance_refs\": [\"guidance:N\", ...].")
    return "\n".join(lines)


def summary_line(pack: Optional[Dict[str, Any]]) -> str:
    items = (pack or {}).get("items") or []
    strong = sum(1 for i in items if i.get("strength") in ("must", "avoid"))
    return f"{len(items)} guidance item(s) in scope ({strong} must/avoid)."
