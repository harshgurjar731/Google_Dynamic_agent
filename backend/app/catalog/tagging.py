"""The one entry point for filing resources under the catalog.

Three modes:
- fast: keyword heuristics, run on every creation path;
- accurate: a model chooses from the real vocabulary;
- bulk: proposals are written to a review file and applied only after review.

Also places process documents on a node. Provenance is recorded on every tag and a
human-stated tag (source user or seed) is never overwritten, because ``set_annotations``
replaces a whole predicate. A foundation agent's domain is fixed by its tier; the name
is trusted over the instructions; ties are broken by depth; and only externally
provided capabilities become requirements.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.catalog import match
from app.catalog.vocab import SYSTEM_DOMAIN, AgentTier, Predicate, SubjectType, coerce_tier

logger = logging.getLogger(__name__)

_PROTECTED_SOURCES = {"user", "seed"}
REVIEW_PATH = Path(__file__).resolve().parent / "seed" / "backfill_review.json"
_TIMEOUT_MS = 45000

_CAPABILITY_HINTS: Dict[str, List[str]] = {
    "capability.governance": ["guardrail", "moderat", "complian", "policy", "safety", "pii", "redact", "audit",
                              "screen", "sanction", "aml", "kyc", "fraud"],
    "capability.reasoning.extraction": ["extract", "parse", "ocr", "read the document", "pull out", "field",
                                        "classif", "categor"],
    "capability.reasoning.assessment": ["assess", "evaluat", "score", "decid", "approve", "underwrit", "triage",
                                        "eligib", "risk", "review", "judge"],
    "capability.reasoning.summarisation": ["summar", "digest", "brief", "report", "overview", "explain"],
    "capability.retrieval": ["search", "retriev", "look up", "lookup", "knowledge", "document librar", "rag",
                             "find information", "query the"],
    "capability.computation": ["calculat", "compute", "math", "sum ", "total", "interest", "amortis", "amortiz",
                               "ratio", "convert", "format"],
}
_EXTERNALLY_PROVIDED = ("capability.retrieval", "capability.integration", "capability.computation")

_SYSTEM_PROMPT = """You file a resource (an agent, tool, connector, workflow or library) under a fixed catalog.

Rules:
- Use only ids that appear in the vocabulary below. Never invent an id.
- Choose the MOST SPECIFIC domain that fits (a subdomain over its domain, a domain over its industry).
- Choose at most 2 domains. Choose none rather than guess.
- A foundation-tier agent (guardrails, moderation, safety screens, formatting, final responses) always has the domain domain.system and no other.
- requires_capability lists only what the resource needs from OUTSIDE itself: retrieval (searching documents or knowledge), integration (reading or writing external systems) and computation (exact calculation). Reasoning and governance are things an agent does itself: list those under provides_capability.
- handles_data_class lists the classes of data it reads or produces: public, internal, financial, pii.
- Trust the name over long instructions when they disagree.

Return only JSON of this shape:
{"tier": "foundation|domain|use_case", "domains": ["domain..."], "requires_capability": ["capability..."], "provides_capability": ["capability..."], "handles_data_class": ["data_class..."], "reason": "one sentence"}"""


def _store():
    from app.catalog import store

    return store


# --------------------------------------------------------------------------- protection
def _is_protected(subject_id: str, predicate: str, subject_type: str = SubjectType.AGENT.value) -> bool:
    try:
        sources = _store().annotation_sources(subject_type, subject_id, predicate)
    except Exception:  # noqa: BLE001 - an unreadable store counts as protected
        return True
    return any(s in _PROTECTED_SOURCES for s in sources.values())


def _write(subject_type: str, subject_id: str, predicate: str, ids: List[str], source: str) -> List[str]:
    store = _store()
    known = [i for i in ids if i in store.known_ids(ids)]
    if not known or _is_protected(subject_id, predicate, subject_type):
        return []
    store.set_annotations(subject_type, subject_id, predicate, known, source)
    return known


# --------------------------------------------------------------------------- heuristics
def _rank_domains(scored: List[Dict[str, Any]]) -> List[str]:
    good = [c for c in scored if c.get("score", 0) >= 1.0 and c["id"] != SYSTEM_DOMAIN]
    good.sort(key=lambda c: (-c["score"], -c["id"].count("."), c["id"]))
    return [c["id"] for c in good]


def propose_domains_for(name: str, body: str = "") -> List[str]:
    readable = re.sub(r"[_\-]+", " ", name or "")
    ranked = _rank_domains(match.score_concepts(readable, "domain"))
    if ranked:
        return ranked[:2]
    return _rank_domains(match.score_concepts(body or "", "domain"))[:2]


def _domains_for(tier: Optional[str], goal: Optional[str], name: str, body: str) -> List[str]:
    if coerce_tier(tier) == AgentTier.FOUNDATION.value:
        return [SYSTEM_DOMAIN]
    if goal:
        hits = [d["id"] for d in match.match_domains(goal, limit=2)]
        if hits:
            return hits
    return propose_domains_for(name, body)


def _propose_capabilities(text: str) -> List[str]:
    low = (text or "").lower()
    return [cap for cap, hints in _CAPABILITY_HINTS.items() if any(h in low for h in hints)]


def _split_capabilities(caps: Iterable[str]) -> Tuple[List[str], List[str]]:
    requires, provides = [], []
    for c in caps:
        (requires if any(c == e or c.startswith(e + ".") for e in _EXTERNALLY_PROVIDED) else provides).append(c)
    return requires, provides


def annotate_agent(agent_id: str, name: str = "", description: str = "", instructions: str = "",
                   tier: Optional[str] = None, goal: Optional[str] = None, source: str = "inferred") -> Dict[str, Any]:
    """Fast tagging of an agent. Never raises; returns what it wrote."""
    written: Dict[str, Any] = {}
    try:
        tier_v = coerce_tier(tier)
        body = f"{description or ''}\n{instructions or ''}"
        st = SubjectType.AGENT.value
        hit = _write(st, agent_id, Predicate.HAS_TIER.value, [f"agent_tier.{tier_v}"], source)
        if hit:
            written[Predicate.HAS_TIER.value] = hit
        hit = _write(st, agent_id, Predicate.SERVES_DOMAIN.value, _domains_for(tier_v, goal, name, body), source)
        if hit:
            written[Predicate.SERVES_DOMAIN.value] = hit
        requires, provides = _split_capabilities(_propose_capabilities(f"{name} {body}"))
        for pred, ids in ((Predicate.REQUIRES_CAPABILITY.value, requires),
                          (Predicate.PROVIDES_CAPABILITY.value, provides)):
            hit = _write(st, agent_id, pred, ids, source) if ids else []
            if hit:
                written[pred] = hit
    except Exception as exc:  # noqa: BLE001
        logger.debug("annotate_agent %s skipped: %s", agent_id, exc)
    return written


def annotate_workflow(workflow_name: str, description: str = "", step_text: str = "", goal: Optional[str] = None,
                      source: str = "inferred") -> Dict[str, Any]:
    written: Dict[str, Any] = {}
    try:
        domains = [d["id"] for d in match.match_domains(goal, limit=2)] if goal else []
        if not domains:
            domains = propose_domains_for(workflow_name, f"{description}\n{step_text}")
        hit = _write(SubjectType.WORKFLOW.value, workflow_name, Predicate.SERVES_DOMAIN.value, domains, source)
        if hit:
            written[Predicate.SERVES_DOMAIN.value] = hit
    except Exception as exc:  # noqa: BLE001
        logger.debug("annotate_workflow %s skipped: %s", workflow_name, exc)
    return written


# --------------------------------------------------------------------------- bulk proposals
def _meta_tier(agent: Dict[str, Any]) -> str:
    meta = agent.get("metadata") or {}
    return coerce_tier(meta.get("tier") or agent.get("tier"))


def propose_for_agents(agents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for a in agents or []:
        tier = _meta_tier(a)
        name = a.get("name") or ""
        body = f"{a.get('description') or ''}\n{a.get('instructions') or ''}"
        domains = [SYSTEM_DOMAIN] if tier == AgentTier.FOUNDATION.value else propose_domains_for(name, body)
        requires, provides = _split_capabilities(_propose_capabilities(f"{name} {body}"))
        out.append({"subject_type": "agent", "subject_id": a.get("id"), "name": name,
                    "annotations": {Predicate.HAS_TIER.value: [f"agent_tier.{tier}"],
                                    Predicate.SERVES_DOMAIN.value: domains,
                                    Predicate.REQUIRES_CAPABILITY.value: requires,
                                    Predicate.PROVIDES_CAPABILITY.value: provides},
                    "confidence": "high" if domains else "low"})
    return out


def propose_for_connectors(connectors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for c in connectors or []:
        name = c.get("name") or c.get("id") or ""
        domains = propose_domains_for(name, c.get("description") or "")
        ann = {Predicate.PROVIDES_CAPABILITY.value: ["capability.integration.read"],
               Predicate.SERVES_DOMAIN.value: domains}
        if c.get("source") == "directory" or c.get("directory"):
            ann[Predicate.EGRESSES_TO.value] = ["data_class.internal"]
        out.append({"subject_type": "connector", "subject_id": c.get("id") or name, "name": name, "annotations": ann,
                    "confidence": "high" if domains else "low"})
    return out


def propose_for_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for t in tools or []:
        name = t.get("name") or ""
        caps = _propose_capabilities(f"{name} {t.get('description') or ''}") or ["capability.computation"]
        domains = propose_domains_for(name, t.get("description") or "")
        out.append({"subject_type": "tool", "subject_id": name, "name": name,
                    "annotations": {Predicate.PROVIDES_CAPABILITY.value: caps,
                                    Predicate.SERVES_DOMAIN.value: domains},
                    "confidence": "high" if domains else "low"})
    return out


def write_review(proposals: List[Dict[str, Any]], path: Optional[Path] = None) -> str:
    target = Path(path) if path else REVIEW_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"note": "Review these proposals, edit or delete entries, then apply them.",
                                  "proposals": proposals}, indent=2), encoding="utf-8")
    return str(target)


def apply_reviewed(path: Optional[Path] = None, source: str = "inferred") -> Dict[str, int]:
    target = Path(path) if path else REVIEW_PATH
    data = json.loads(target.read_text(encoding="utf-8"))
    out = {"subjects": 0, "annotations": 0, "skipped": 0}
    store = _store()
    for p in data.get("proposals") or []:
        wrote = False
        for pred, ids in (p.get("annotations") or {}).items():
            ids = [i for i in ids or [] if i]
            known = [i for i in ids if i in store.known_ids(ids)]
            out["skipped"] += len(ids) - len(known)
            if known:
                out["annotations"] += store.set_annotations(p["subject_type"], p["subject_id"], pred, known, source)
                wrote = True
        out["subjects"] += int(wrote)
    return out


# --------------------------------------------------------------------------- accurate mode
def _vocabulary_block() -> str:
    store = _store()
    lines: List[str] = []
    for scheme in ("domain", "capability", "data_class"):
        lines.append(f"## {scheme}")
        for c in store.list_concepts(scheme):
            if c["id"] == SYSTEM_DOMAIN:
                lines.append(f"- {c['id']} — System (foundation-tier agents only)")
                continue
            d = (c.get("definition") or "")[:90]
            lines.append(f"{'  ' * c.get('level', 0)}- {c['id']} — {c['label']}{': ' + d if d else ''}")
    return "\n".join(lines)


def _clean(ids: Any, prefix: str, known: set, limit: int) -> List[str]:
    if not isinstance(ids, list):
        return []
    out = [i for i in dict.fromkeys(str(x) for x in ids) if i.startswith(prefix) and i in known]
    return out[:limit]


async def classify(client: Any, name: str, description: str = "", instructions: str = "",
                   subject_kind: str = "agent", model: Optional[str] = None) -> Dict[str, Any]:
    from app.config import settings
    from app.core.decision import parse_json

    try:
        vocab = _vocabulary_block()
        user = (f"Vocabulary:\n{vocab}\n\nResource kind: {subject_kind}\nName: {name}\n"
                f"Description: {description or '(none)'}\nInstructions:\n{(instructions or '(none)')[:4000]}")
        res = await client.chat.complete_async(model=model or settings.ORCHESTRATOR_MODEL,
                                               messages=[{"role": "system", "content": _SYSTEM_PROMPT},
                                                         {"role": "user", "content": user}],
                                               temperature=0, response_format={"type": "json_object"},
                                               timeout_ms=_TIMEOUT_MS)
        raw = res["choices"][0]["message"]["content"]
        data = parse_json(raw, {}) or {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("classify %s failed: %s", name, exc)
        return {}
    known = {c["id"] for s in ("domain", "capability", "data_class") for c in _store().list_concepts(s)}
    out: Dict[str, Any] = {
        "tier": coerce_tier(data.get("tier")) if data.get("tier") else None,
        "domains": _clean(data.get("domains"), "domain.", known, 2),
        "requires_capability": _clean(data.get("requires_capability"), "capability.", known, 4),
        "provides_capability": _clean(data.get("provides_capability"), "capability.", known, 4),
        "handles_data_class": _clean(data.get("handles_data_class"), "data_class.", known, 4),
        "reason": str(data.get("reason") or "")[:300],
    }
    if subject_kind == "agent" and out["tier"] == AgentTier.FOUNDATION.value:
        out["domains"] = [SYSTEM_DOMAIN]
    return out


def apply_classification(subject_type: str, subject_id: str, result: Dict[str, Any], source: str = "llm",
                         include_tier: bool = True) -> Dict[str, List[str]]:
    written: Dict[str, List[str]] = {}
    if not result:
        return written
    pairs = [(Predicate.SERVES_DOMAIN.value, result.get("domains") or []),
             (Predicate.REQUIRES_CAPABILITY.value, result.get("requires_capability") or []),
             (Predicate.PROVIDES_CAPABILITY.value, result.get("provides_capability") or []),
             (Predicate.HANDLES_DATA_CLASS.value, result.get("handles_data_class") or [])]
    if include_tier and subject_type == SubjectType.AGENT.value and result.get("tier"):
        pairs.insert(0, (Predicate.HAS_TIER.value, [f"agent_tier.{result['tier']}"]))
    for pred, ids in pairs:
        if ids:
            hit = _write(subject_type, subject_id, pred, list(ids), source)
            if hit:
                written[pred] = hit
    return written


async def classify_and_apply(client: Any, subject_type: str, subject_id: str, name: str = "",
                             description: str = "", instructions: str = "", source: str = "llm",
                             include_tier: bool = False) -> Dict[str, List[str]]:
    """Never raises."""
    try:
        result = await classify(client, name, description, instructions, subject_kind=str(subject_type))
        return apply_classification(str(subject_type), subject_id, result, source, include_tier)
    except Exception as exc:  # noqa: BLE001
        logger.debug("classify_and_apply %s %s skipped: %s", subject_type, subject_id, exc)
        return {}


async def tag(subject_type: str, subject_id: str, mode: str = "fast", client: Any = None, name: str = "",
              description: str = "", instructions: str = "", tier: Optional[str] = None,
              goal: Optional[str] = None) -> Dict[str, Any]:
    if mode == "accurate" and client is not None:
        wrote = await classify_and_apply(client, subject_type, subject_id, name, description, instructions,
                                         include_tier=tier is None)
        if wrote:
            return wrote
    if subject_type == SubjectType.WORKFLOW.value:
        return annotate_workflow(subject_id, description, instructions, goal)
    if subject_type == SubjectType.AGENT.value:
        return annotate_agent(subject_id, name, description, instructions, tier, goal)
    domains = propose_domains_for(name or subject_id, f"{description}\n{instructions}")
    hit = _write(subject_type, subject_id, Predicate.SERVES_DOMAIN.value, domains, "inferred")
    return {Predicate.SERVES_DOMAIN.value: hit} if hit else {}


# --------------------------------------------------------------------------- placing process documents
def _place_norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _place_names(concept: Dict[str, Any]) -> List[str]:
    leaf = str(concept.get("id") or "").rsplit(".", 1)[-1].replace("_", " ")
    names = [concept.get("label"), leaf] + [s.lstrip("!") for s in concept.get("synonyms") or [] if isinstance(s, str)]
    return [n for n in dict.fromkeys(_place_norm(x) for x in names) if n]


def _place_parse(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}
    return {}


def _place_result(concept_id: Optional[str], method: str, path: Optional[List[str]] = None) -> Dict[str, Any]:
    c = _store().get_concept(concept_id) if concept_id else None
    return {"concept_id": concept_id, "label": (c or {}).get("label"), "method": method,
            "path": path if path is not None else (_store().tree_path(concept_id) if concept_id else [])}


def _place_match(scheme: str, wanted: Any, within: Optional[List[str]] = None) -> Optional[str]:
    w = _place_norm(wanted)
    if not w:
        return None
    pool = _store().list_concepts(scheme)
    if within is not None:
        allowed = set(within)
        pool = [c for c in pool if c["id"] in allowed]
    for c in pool:
        if c["id"] == SYSTEM_DOMAIN:
            continue
        if w in _place_names(c):
            return c["id"]
    return None


def place_from_document(doc: Any) -> Optional[Dict[str, Any]]:
    store = _store()
    data = _place_parse(doc)
    hierarchy = data.get("hierarchy") if isinstance(data.get("hierarchy"), dict) else data
    current: Optional[str] = None
    for key in ("industry", "domain", "subdomain"):
        within = store.descendants(current, include_self=False) if current else None
        hit = _place_match("domain", hierarchy.get(key), within)
        if hit:
            current = hit
    if current is None:
        return None
    procs = store.processes_under([current], include_ancestors=False)
    for key in ("subprocess", "process"):
        hit = _place_match("process", hierarchy.get(key) or (data.get("name") if key == "process" else None), procs)
        if hit:
            return _place_result(hit, "document")
    return _place_result(current, "document")


def place_from_goal(goal: str) -> Optional[Dict[str, Any]]:
    from app.config import settings
    from app.process import resolver

    if not goal:
        return None
    # The resolver's candidates use the scale PROCESS_MATCH_MIN_SCORE is set for (3 per label word);
    # match.score_concepts (about 1-2) could never reach it.
    candidates = resolver.candidates_for(goal)
    if candidates and candidates[0]["score"] >= float(settings.PROCESS_MATCH_MIN_SCORE):
        return _place_result(candidates[0]["concept_id"], "goal")
    scope = match.scope_for_goal(goal)
    if scope.get("scoped") and scope.get("domains"):
        return _place_result(scope["domains"][0]["id"], "goal")
    return None


def place_document(raw: Any, goal: Optional[str] = None, chosen: Optional[str] = None) -> Dict[str, Any]:
    """Never raises."""
    try:
        if chosen and _store().get_concept(chosen):
            return _place_result(chosen, "chosen")
        hit = place_from_document(raw)
        if hit:
            return hit
        hit = place_from_goal(goal or "")
        if hit:
            return hit
    except Exception as exc:  # noqa: BLE001
        logger.debug("place_document failed: %s", exc)
    return {"concept_id": None, "label": None, "method": "none", "path": []}
