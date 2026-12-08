"""Decides which process documents a build uses.

The uploaded or picked documents when they are valid; otherwise the best lexical match
in the process inventory under the goal's scope (plus related subprocess documents);
otherwise none. Matching is lexical on purpose: a model call here would add latency to
every build to catch a few synonyms. Also builds the "Industry › … › Process" breadcrumb.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from app.config import settings

logger = logging.getLogger(__name__)

_MAX_RELATED = 3
_DOC_HIT_WEIGHT = 0.75
_DOC_HIT_MAX = 3


def _tokens(text: Any) -> List[str]:
    from app.catalog.match import PROCESS_STOPWORDS, tokens

    return tokens(text, PROCESS_STOPWORDS)


def breadcrumb(concept_id: Optional[str]) -> str:
    if not concept_id:
        return ""
    from app.catalog import store as cstore

    try:
        labels = []
        for cid in cstore.tree_path(concept_id):
            c = cstore.get_concept(cid)
            labels.append(c["label"] if c else cid)
        return " › ".join(labels)
    except Exception:  # noqa: BLE001
        return concept_id


def _decorate(doc: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(doc)
    cid = doc.get("concept_id")
    if cid:
        from app.catalog import store as cstore

        c = cstore.get_concept(cid)
        out["label"] = c["label"] if c else cid
        out["path"] = breadcrumb(cid)
    else:
        out["label"] = doc.get("title") or "Unfiled upload"
        out["path"] = "Unfiled upload"
    return out


def _doc_words(doc: Optional[Dict[str, Any]]) -> Set[str]:
    content = (doc or {}).get("content") if isinstance(doc, dict) else None
    if not isinstance(content, dict):
        return set()
    parts: List[str] = [str(content.get("objective") or "")]
    for t in content.get("triggers") or []:
        if isinstance(t, dict):
            parts.append(str(t.get("description") or ""))
    for s in content.get("stages") or []:
        if isinstance(s, dict):
            parts.append(str(s.get("name") or ""))
    return set(_tokens(" ".join(parts)))


def score(goal_tokens: Iterable[str], concept: Dict[str, Any], doc: Optional[Dict[str, Any]] = None,
          scope_domains: Optional[Set[str]] = None) -> Tuple[float, str]:
    goal = set(goal_tokens or [])
    if not goal:
        return 0.0, ""
    why: List[str] = []
    total = 0.0
    label_hits = goal & set(_tokens(concept.get("label")))
    total += 3 * len(label_hits)
    syn_hits = (goal & set(_tokens(" ".join(concept.get("synonyms") or [])))) - label_hits
    total += 2 * len(syn_hits)
    def_hits = (goal & set(_tokens(concept.get("definition")))) - label_hits - syn_hits
    total += len(def_hits)
    if label_hits:
        why.append("name: " + ", ".join(sorted(label_hits)))
    if syn_hits:
        why.append("synonyms: " + ", ".join(sorted(syn_hits)))
    if def_hits:
        why.append("definition: " + ", ".join(sorted(def_hits)))
    doc_hits = (goal & _doc_words(doc)) - label_hits - syn_hits - def_hits
    if doc_hits:
        n = min(len(doc_hits), _DOC_HIT_MAX)
        total += _DOC_HIT_WEIGHT * n
        why.append("document: " + ", ".join(sorted(doc_hits)[:_DOC_HIT_MAX]))
    if scope_domains:
        from app.catalog import store as cstore

        dom = cstore.domain_of(concept["id"])
        if dom and (dom in scope_domains or set(cstore.ancestors(dom)) & scope_domains):
            total += 2
            why.append("under a matched domain")
    return round(total, 2), "; ".join(why)


def _scope_domain_ids(scope: Optional[Dict[str, Any]]) -> Set[str]:
    if not scope or not scope.get("scoped"):
        return set()
    return {d["id"] for d in scope.get("domains") or [] if isinstance(d, dict) and d.get("id")}


def candidates_for(goal: str, scope: Optional[Dict[str, Any]] = None, limit: int = 8) -> List[Dict[str, Any]]:
    from app.catalog import store as cstore
    from app.process import store as pstore

    domains = _scope_domain_ids(scope)
    all_processes = {c["id"]: c for c in cstore.list_concepts("process")}
    if domains:
        pool = [cid for cid in cstore.processes_under(domains) if cid in all_processes]
    else:
        pool = list(all_processes)
    if not pool:
        return []
    active = pstore.active_for(pool)
    goal_tokens = _tokens(goal)
    out: List[Dict[str, Any]] = []
    for cid in pool:
        concept = all_processes[cid]
        doc = active.get(cid)
        s, why = score(goal_tokens, concept, doc, domains)
        if s <= 0:
            continue
        level = concept.get("level")
        out.append({"concept_id": cid, "label": concept["label"],
                    "level": cstore.level_name("process", level if isinstance(level, int) else 0),
                    "score": s, "why": why, "has_document": doc is not None,
                    "document_id": doc["id"] if doc else None, "document_version": doc["version"] if doc else None,
                    "path": breadcrumb(cid)})
    out.sort(key=lambda c: (-c["score"], not c["has_document"], c["label"]))
    return out[:limit]


def _where(scope: Optional[Dict[str, Any]]) -> str:
    from app.catalog.match import describe_scope

    if scope and scope.get("scoped"):
        return describe_scope(scope)
    return "this request"


def _from_inventory(goal: str, scope: Optional[Dict[str, Any]], prefix: str = "") -> Dict[str, Any]:
    from app.catalog import store as cstore
    from app.process import store as pstore

    scope_label = _where(scope)
    base = {"mode": "none", "documents": [], "candidates": [], "rejected": [], "scope_label": scope_label}
    try:
        candidates = candidates_for(goal, scope)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Process candidate lookup failed: %s", exc)
        return {**base, "message": prefix + "Process lookup failed — continuing without process knowledge."}
    base["candidates"] = candidates
    if not candidates:
        return {**base, "message": prefix + f"No process is defined for {scope_label} — continuing without "
                                            "process knowledge."}
    with_docs = [c for c in candidates if c["has_document"]]
    if not with_docs:
        return {**base, "message": prefix + f"{len(candidates)} process(es) exist for {scope_label} but none has a "
                                            "valid document — continuing without process knowledge."}
    best = with_docs[0]
    threshold = float(getattr(settings, "PROCESS_MATCH_MIN_SCORE", 3.0) or 3.0)
    if best["score"] < threshold:
        return {**base, "message": prefix + f"No process matched the request closely enough (best: {best['label']}, "
                                            f"score {best['score']} < {threshold}) — continuing without process "
                                            "knowledge."}
    primary = pstore.get_document(best["document_id"])
    docs = [_decorate(primary)] if primary else []
    related_ids = [c for c in cstore.descendants(best["concept_id"], include_self=False)]
    for cid, doc in pstore.active_for(related_ids).items():
        if len(docs) > _MAX_RELATED:
            break
        docs.append(_decorate(doc))
    return {**base, "mode": "inventory", "documents": docs,
            "message": prefix + f"Matched {best['label']} from the process inventory (score {best['score']}: "
                                f"{best['why']})."}


def resolve(goal: str, scope: Optional[Dict[str, Any]] = None,
            document_ids: Optional[Iterable[Any]] = None) -> Dict[str, Any]:
    from app.process import store as pstore

    ids = [i for i in (document_ids or []) if i not in (None, "")]
    if ids:
        docs = pstore.get_documents(ids)
        valid = [d for d in docs if d.get("status") == "valid" and isinstance(d.get("content"), dict)]
        rejected = [{"id": d["id"], "title": d.get("title"), "status": d.get("status"), "summary": d.get("summary")}
                    for d in docs if d not in valid]
        found = {d["id"] for d in docs}
        rejected += [{"id": i, "title": None, "status": "missing", "summary": "Not found."}
                     for i in ids if str(i).isdigit() and int(i) not in found]
        if valid:
            return {"mode": "uploaded", "documents": [_decorate(d) for d in valid], "candidates": [],
                    "rejected": rejected, "scope_label": _where(scope),
                    "message": f"Using {len(valid)} attached process document(s)."}
        reasons = "; ".join(f"{r.get('title') or r['id']}: {r.get('status')}" for r in rejected) or "none were valid"
        out = _from_inventory(goal, scope, prefix=f"Not using the attached documents: {reasons}. ")
        out["rejected"] = rejected
        return out
    return _from_inventory(goal, scope)


def documents_for_subject(subject_type: str, subject_id: Any) -> List[Dict[str, Any]]:
    from app.catalog import store as cstore
    from app.catalog.vocab import Predicate
    from app.process import store as pstore

    try:
        ann = cstore.annotations_for(subject_type, str(subject_id))
        concepts = ann.get(Predicate.IMPLEMENTS_PROCESS.value) or []
        return [_decorate(d) for d in pstore.active_for(concepts).values()]
    except Exception as exc:  # noqa: BLE001
        logger.debug("Process documents for %s %s not found: %s", subject_type, subject_id, exc)
        return []
