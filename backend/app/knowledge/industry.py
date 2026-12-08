"""Scoped retrieval, ranking and rendering of industry knowledge for planning and codegen.

Industry knowledge (``knowledge_items`` rows with ``kind="reference"``) is filed on one
node of the domain tree (industry › domain › subdomain). This module decides which
items a build sees and renders them for each planning decision and for tool/activity
specifications. Unscoped runs deliberately get nothing: facts from an industry the
request is not about are noise. Process concepts are mapped to their domain through the
``part_of_domain`` link.
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.catalog.match import QUESTION_STOPWORDS, tokens

logger = logging.getLogger(__name__)

FORCE_LABEL = {"must": "MANDATORY", "avoid": "PROHIBITED", "should": "RECOMMENDED", "may": "INFO", None: "INFO"}
FORCE_WEIGHT = {"must": 3.0, "avoid": 3.0, "should": 1.5, "may": 0.5, None: 0.5}
CATEGORY_WEIGHT = {"regulation": 1.0, "business_rule": 0.75, "risk": 0.5, "standard": 0.5, "metric": 0.4,
                   "process": 0.2, "definition": 0.0}
_CATEGORY_LABEL = {"regulation": "Regulation", "business_rule": "Business rule", "risk": "Risk",
                   "standard": "Standard", "metric": "Metric", "process": "Process", "definition": "Definition"}
_PLANNING = ("archetype", "decomposition", "design", "topology", "data_flow", "guardrail", "agent_rules", "revision",
             "agent_tools", "agent_connectors", "agent_libraries", "agent_identity", "agent_instructions",
             "agent_guardrail")
CATEGORY_VIEWS: Dict[str, Tuple[str, ...]] = {
    "regulation": _PLANNING + ("code",),
    "business_rule": ("decomposition", "design", "topology", "data_flow", "agent_rules", "agent_instructions",
                      "revision", "code"),
    "risk": ("guardrail", "agent_guardrail", "agent_rules", "topology", "design", "revision", "code"),
    "standard": ("design", "data_flow", "agent_tools", "agent_connectors", "agent_instructions", "code"),
    "metric": ("design", "data_flow", "agent_instructions", "code"),
    "process": ("decomposition", "design", "topology", "revision"),
    "definition": ("agent_instructions", "design", "agent_identity", "agent_libraries", "data_flow", "code"),
}
REFS_INSTRUCTION = ("In your JSON answer, list the ids of the industry items you relied on as "
                    "\"industry_refs\": [\"industry:N\", ...].")


def setting(name: str, default: Any = None) -> Any:
    from app.config import settings

    return getattr(settings, name, default)


def _ref(item: Dict[str, Any]) -> str:
    return f"industry:{item['id']}"


# --------------------------------------------------------------------------- tree
def check_node(concept_id: Optional[str]) -> Optional[str]:
    """None when the node may hold industry knowledge, else the reason it may not."""
    from app.catalog import store
    from app.catalog.vocab import SYSTEM_DOMAIN

    if not concept_id:
        return "Choose the industry, domain or subdomain this knowledge belongs to."
    c = store.get_concept(concept_id)
    if c is None:
        return f"Concept '{concept_id}' does not exist."
    if c["scheme_id"] != "domain":
        return "Industry knowledge is filed on the domain tree (industry, domain or subdomain), not on a process."
    if concept_id == SYSTEM_DOMAIN or concept_id.startswith(SYSTEM_DOMAIN + "."):
        return "System is not an industry; choose an industry, domain or subdomain."
    return None


def path_label(concept_id: str) -> str:
    from app.catalog import store

    try:
        labels = []
        for cid in store.ancestors(concept_id)[::-1]:
            c = store.get_concept(cid)
            labels.append(c["label"] if c else cid)
        return " › ".join(labels) or concept_id
    except Exception:  # noqa: BLE001
        return concept_id


def _depth(concept_id: str) -> int:
    from app.catalog import store

    try:
        return max(1, len(store.ancestors(concept_id)))
    except Exception:  # noqa: BLE001
        return 1


def run_domains(concept_ids: Iterable[str]) -> List[str]:
    from app.catalog import store
    from app.catalog.vocab import SYSTEM_DOMAIN

    out: List[str] = []
    for cid in concept_ids or []:
        c = store.get_concept(cid) if cid else None
        if c is None:
            continue
        if c["scheme_id"] == "process":
            cid = store.domain_of(cid)
            if not cid:
                continue
        elif c["scheme_id"] != "domain":
            continue
        if cid != SYSTEM_DOMAIN and cid not in out:
            out.append(cid)
    return out


def scope(domains: Iterable[str], narrower: Optional[bool] = None) -> Dict[str, Tuple[str, int]]:
    """concept id -> (relation exact|inherited|narrower, distance)."""
    from app.catalog import store

    narrower = setting("INDUSTRY_INCLUDE_NARROWER", True) if narrower is None else narrower
    out: Dict[str, Tuple[str, int]] = {}
    for d in domains:
        out[d] = ("exact", 0)
        for i, a in enumerate(store.ancestors(d, include_self=False)):
            if a not in out or out[a][0] != "exact":
                out.setdefault(a, ("inherited", i + 1))
        if narrower:
            for n in store.descendants(d, include_self=False):
                out.setdefault(n, ("narrower", 1))
    return out


def _jurisdiction_ok(item_j: Optional[str], allowed: List[str]) -> bool:
    j = (item_j or "global").upper()
    if j == "GLOBAL" or not allowed:
        return True
    return any(j == a or j.startswith(a + "-") for a in allowed)


def _cos(a: Optional[List[float]], b: Optional[List[float]]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def select(goal: str, concept_ids: Iterable[str], items: List[Dict[str, Any]],
           query_vector: Optional[List[float]] = None, process_text: str = "",
           process_vector: Optional[List[float]] = None, limit: Optional[int] = None,
           narrower: Optional[bool] = None) -> List[Dict[str, Any]]:
    domains = run_domains(concept_ids)
    if not domains:
        return []
    rel = scope(domains, narrower)
    allowed = [j.strip().upper() for j in str(setting("INDUSTRY_JURISDICTIONS", "") or "").split(",") if j.strip()]
    goal_words = set(tokens(goal, QUESTION_STOPWORDS))
    proc_words = set(tokens(process_text, QUESTION_STOPWORDS)) if process_text else set()
    out = []
    for it in items:
        cid = it.get("concept_id")
        if cid not in rel or not _jurisdiction_ok(it.get("jurisdiction"), allowed):
            continue
        relation, dist = rel[cid]
        words = set(tokens(f"{it.get('title')} {it.get('body')} {' '.join(it.get('tags') or [])}", QUESTION_STOPWORDS))
        overlap = len(goal_words & words)
        cos_goal = _cos(query_vector, it.get("embedding"))
        if relation == "narrower" and overlap < 2 and cos_goal < 0.55:
            continue
        score = FORCE_WEIGHT.get(it.get("strength"), 0.5) + CATEGORY_WEIGHT.get(it.get("category") or "", 0.0)
        score += overlap + 6 * cos_goal
        score += 3.0 if relation == "exact" else (0.5 * dist if relation == "inherited" else -1.0)
        score += 0.4 * min(len(proc_words & words), 6) + 3 * _cos(process_vector, it.get("embedding"))
        row = {k: v for k, v in it.items() if k != "embedding"}
        row.update({"score": round(score, 4), "relation": relation})
        out.append(row)
    out.sort(key=lambda r: (-r["score"], r["id"]))
    return out[:int(limit or setting("INDUSTRY_PACK_SIZE", 20))]


def views_for(item: Dict[str, Any]) -> Tuple[str, ...]:
    return CATEGORY_VIEWS.get(item.get("category") or "", ("design",))


def build_pack(items: List[Dict[str, Any]], domains: List[str], mode: str = "auto") -> Dict[str, Any]:
    enriched = []
    views: Dict[str, List[int]] = {}
    for it in items:
        cid = it.get("concept_id") or ""
        row = {**it, "path": path_label(cid), "level": _depth(cid)}
        enriched.append(row)
        for v in views_for(it):
            views.setdefault(v, []).append(it["id"])
    return {"enabled": mode != "off" and bool(enriched), "mode": mode,
            "message": f"{len(enriched)} industry item(s) for {', '.join(path_label(d) for d in domains)}"
            if enriched else "No industry knowledge for this request's domains.",
            "domains": [{"id": d, "path": path_label(d)} for d in domains], "items": enriched,
            "refs": {_ref(i): {"id": i["id"], "title": i.get("title"), "category": i.get("category"),
                               "strength": i.get("strength"), "concept_id": i.get("concept_id")} for i in enriched},
            "views": views}


def _line(it: Dict[str, Any]) -> str:
    body = " ".join(str(it.get("body") or "").split())
    cap = int(setting("INDUSTRY_BODY_CHARS", 700))
    if len(body) > cap:
        body = body[:cap - 1] + "…"
    parts = [FORCE_LABEL.get(it.get("strength"), "INFO"), _CATEGORY_LABEL.get(it.get("category") or "", "Fact"),
             str(it.get("jurisdiction") or "global").upper() if (it.get("jurisdiction") or "global") != "global"
             else "GLOBAL"]
    if it.get("as_of"):
        parts.append(f"as of {it['as_of']}")
    parts.append(it.get("path") or it.get("concept_id") or "")
    return f"- [{_ref(it)}] {' · '.join(p for p in parts if p)} — {it.get('title')}: {body}"


def render(pack: Optional[Dict[str, Any]], view: str, limit: Optional[int] = None, focus: Any = None,
           refs: bool = True) -> str:
    if not pack or not pack.get("enabled"):
        return ""
    ids = set((pack.get("views") or {}).get(view) or [])
    items = [i for i in pack.get("items") or [] if i["id"] in ids]
    if not items:
        return ""
    if focus:
        fw = set(tokens(str(focus), QUESTION_STOPWORDS))
        items = sorted(items, key=lambda i: (-(float(i.get("score") or 0) + 1.5 * len(
            fw & set(tokens(f"{i.get('title')} {i.get('body')}", QUESTION_STOPWORDS)))), i["id"]))
    items = items[:int(limit or setting("INDUSTRY_VIEW_SIZE", 6))]
    paths = ", ".join(d["path"] for d in pack.get("domains") or [])
    lines = [f"── INDUSTRY KNOWLEDGE: {paths} ──",
             "MANDATORY and PROHIBITED items are obligations the plan must meet; RECOMMENDED items should be followed "
             "unless the request says otherwise; INFO items are context."]
    lines += [_line(i) for i in items]
    if refs:
        lines.append(REFS_INSTRUCTION)
    return "\n".join(lines)


def code_items(pack: Optional[Dict[str, Any]], text: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    if not pack or not pack.get("enabled"):
        return []
    ids = set((pack.get("views") or {}).get("code") or [])
    words = set(tokens(text, QUESTION_STOPWORDS))
    ranked = []
    for it in pack.get("items") or []:
        if it["id"] not in ids:
            continue
        iw = set(tokens(f"{it.get('title')} {it.get('body')}", QUESTION_STOPWORDS))
        overlap = len(words & iw)
        if it.get("category") == "definition" and not overlap:
            continue
        ranked.append((float(it.get("score") or 0) + overlap, it))
    ranked.sort(key=lambda p: (-p[0], p[1]["id"]))
    out = []
    for _, it in ranked[:int(limit or setting("INDUSTRY_CODE_ITEMS", 6))]:
        out.append({"ref": _ref(it), "title": it.get("title"), "category": it.get("category"),
                    "force": FORCE_LABEL.get(it.get("strength"), "INFO"), "jurisdiction": it.get("jurisdiction"),
                    "as_of": it.get("as_of"), "path": it.get("path"), "body": it.get("body")})
    return out


def render_for_code(items: List[Dict[str, Any]], refs: bool = False) -> str:
    if not items:
        return ""
    lines = ["## Industry knowledge the code must follow",
             "Implement MANDATORY rules exactly and never do what a PROHIBITED item forbids; use the definitions and "
             "metrics as stated."]
    for it in items:
        tag = f"[{it['ref']}] " if refs else ""
        asof = f", as of {it['as_of']}" if it.get("as_of") else ""
        lines.append(f"- {tag}{it['force']} {it.get('category')} ({it.get('jurisdiction') or 'global'}{asof}) — "
                     f"{it['title']}: {' '.join(str(it.get('body') or '').split())}")
    return "\n".join(lines)


async def resolve(client: Any, goal: str, concept_ids: Iterable[str], process: Optional[Dict[str, Any]] = None,
                  mode: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The run's industry pack, end to end; never raises."""
    from app.knowledge import embed, store

    try:
        mode = (mode or setting("INDUSTRY_KNOWLEDGE_MODE", "auto") or "auto").lower()
        if mode == "off":
            return None
        domains = run_domains(concept_ids)
        if not domains or not store.has_active_industry():
            return None
        items = await asyncio.to_thread(store.list_items, kind="reference", status="active", embedding=True)
        if not items:
            return None
        process_text = str((process or {}).get("text") or "")
        qv = pv = None
        if client is not None and any(i.get("embedding") for i in items):
            qv = await embed.embed_query(client, goal)
            if process_text:
                pv = await embed.embed_query(client, process_text[:4000])
        chosen = await asyncio.to_thread(select, goal, domains, items, qv, process_text, pv)
        return build_pack(chosen, domains, mode)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Industry knowledge unavailable for this run: %s", exc)
        return None


def to_event(pack: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not pack:
        return {"enabled": False, "items": [], "domains": []}
    return {"enabled": pack.get("enabled"), "mode": pack.get("mode"), "message": pack.get("message"),
            "domains": pack.get("domains"),
            "items": [{"ref": _ref(i), "title": i.get("title"), "category": i.get("category"),
                       "force": FORCE_LABEL.get(i.get("strength"), "INFO"), "path": i.get("path"),
                       "relation": i.get("relation"), "score": i.get("score")} for i in pack.get("items") or []]}


def summary_line(pack: Optional[Dict[str, Any]]) -> str:
    if not pack or not pack.get("items"):
        return "No industry knowledge for this request."
    items = pack["items"]
    strong = sum(1 for i in items if i.get("strength") in ("must", "avoid"))
    return f"{len(items)} industry item(s) ({strong} mandatory/prohibited) for " \
           f"{', '.join(d['path'] for d in pack.get('domains') or [])}."
