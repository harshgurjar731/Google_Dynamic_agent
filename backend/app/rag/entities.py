"""Normalise, merge and shape what the extractor returned.

Per-chunk extractions become one reviewable draft; edited drafts are re-sanitised;
graph rows are produced for commit, enforcing the library's closed vocabulary when it
has one. A missing endpoint drops the relation and never invents the node (a lost edge
is recoverable, a fabricated node is not). An unknown type under a schema is kept and
flagged, not silently folded: that flag says the ontology needs a new version.
Endpoint matching ignores type. Pure, apart from ``Schema.for_library``.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

MAX_EVIDENCE = 400
MAX_DESCRIPTION = 600
MAX_NAME = 200
_MAX_ALIASES = 8
_MAX_MENTIONS = 10

# Surrounding punctuation and quotes. (Legal-form noise such as "Ltd" is kept.)
_TRIM = re.compile(r"^[\s\"'`“”‘’.,;:!?()\[\]{}<>-]+|[\s\"'`“”‘’.,;:!?()\[\]{}<>-]+$")
_NON_WORD = re.compile(r"[^a-z0-9\s&/-]")
_PREDICATE_CLEAN = re.compile(r"[^a-z0-9]+")

_GENERIC_ALIASES = {
    "person": "Person", "people": "Person", "individual": "Person", "employee": "Person", "role": "Person",
    "organization": "Organization", "organisation": "Organization", "company": "Organization",
    "corporation": "Organization", "business": "Organization", "supplier": "Organization",
    "vendor": "Organization", "customer": "Organization", "team": "Organization", "department": "Organization",
    "agency": "Organization", "institution": "Organization", "bank": "Organization",
    "product": "Product", "service": "Product", "offering": "Product",
    "process": "Process", "procedure": "Process", "workflow": "Process", "activity": "Process",
    "metric": "Metric", "kpi": "Metric", "measure": "Metric", "indicator": "Metric",
    "regulation": "Regulation", "law": "Regulation", "policy": "Regulation", "standard": "Regulation",
    "rule": "Regulation", "requirement": "Regulation",
    "system": "System", "software": "System", "application": "System", "platform": "System", "tool": "System",
    "database": "System",
    "location": "Location", "place": "Location", "country": "Location", "city": "Location", "region": "Location",
    "site": "Location",
    "event": "Event", "incident": "Event", "meeting": "Event", "date": "Event",
    "concept": "Concept", "topic": "Concept", "term": "Concept", "idea": "Concept",
}


def normalize_name(name: Any) -> str:
    s = _TRIM.sub("", str(name or "")).lower()
    s = _NON_WORD.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


class Schema:
    def __init__(self, types: Iterable[str], predicates: Iterable[str]) -> None:
        self.types = list(types or [])
        self.predicates = list(predicates or [])
        self._types = {t.lower(): t for t in self.types}
        self._preds = {p.lower(): p for p in self.predicates}

    @classmethod
    def for_library(cls, library_id: Optional[str]) -> Optional["Schema"]:
        if not library_id:
            return None
        from app.rag import library_ontology

        o = library_ontology.get_approved(library_id)
        if not o or not o.get("entity_types"):
            return None
        return cls([t["name"] for t in o["entity_types"]], [p["name"] for p in o.get("predicates") or []])

    def match_type(self, value: Any) -> Optional[str]:
        return self._types.get(str(value or "").strip().lower())

    def match_predicate(self, value: Any) -> Optional[str]:
        return self._preds.get(str(value or "").strip().lower())


def _generic_type(value: Any) -> str:
    v = str(value or "").strip()
    low = v.lower()
    if low in _GENERIC_ALIASES:
        return _GENERIC_ALIASES[low]
    for t in set(_GENERIC_ALIASES.values()):
        if t.lower() == low:
            return t
    return "Concept"


def coerce_type(value: Any, schema: Optional[Schema] = None) -> Tuple[str, bool]:
    """Returns (type, unmapped)."""
    if schema is None:
        return _generic_type(value), False
    hit = schema.match_type(value)
    if hit:
        return hit, False
    alias = _GENERIC_ALIASES.get(str(value or "").strip().lower())
    if alias and schema.match_type(alias):
        return schema.match_type(alias), False
    return str(value or "Concept").strip() or "Concept", True


def coerce_predicate(value: Any, schema: Optional[Schema] = None) -> Tuple[str, bool]:
    s = _PREDICATE_CLEAN.sub("_", str(value or "").lower()).strip("_")[:60] or "related_to"
    if schema is None or not schema.predicates:
        return s, False
    hit = schema.match_predicate(s) or schema.match_predicate(value)
    return (hit, False) if hit else (s, True)


def _conf(v: Any, default: float = 0.7) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, f))


def normalize_entity(raw: Any, chunk_index: int = 0, source: str = "llm",
                     schema: Optional[Schema] = None) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    name = _TRIM.sub("", str(raw.get("name") or "")).strip()[:MAX_NAME]
    norm = normalize_name(name)
    if not norm:
        return None
    typ, unmapped = coerce_type(raw.get("type"), schema)
    aliases: List[str] = []
    for a in raw.get("aliases") or []:
        a = _TRIM.sub("", str(a)).strip()[:MAX_NAME]
        if a and normalize_name(a) != norm and a not in aliases:
            aliases.append(a)
    quote = str(raw.get("evidence") or raw.get("quote") or "")[:MAX_EVIDENCE]
    mentions = raw.get("mentions") if isinstance(raw.get("mentions"), list) else \
        [{"chunk_index": chunk_index, "quote": quote}]
    return {"name": name, "normalized": norm, "type": typ, "unmapped": unmapped,
            "description": str(raw.get("description") or "")[:MAX_DESCRIPTION], "aliases": aliases[:_MAX_ALIASES],
            "confidence": _conf(raw.get("confidence")), "source": raw.get("source") or source,
            "mentions": [{"chunk_index": int(m.get("chunk_index") or 0), "quote": str(m.get("quote") or "")[:MAX_EVIDENCE]}
                         for m in mentions if isinstance(m, dict)][:_MAX_MENTIONS]}


def normalize_relation(raw: Any, source: str = "llm", schema: Optional[Schema] = None) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    s_name = _TRIM.sub("", str(raw.get("source") or "")).strip()[:MAX_NAME]
    t_name = _TRIM.sub("", str(raw.get("target") or "")).strip()[:MAX_NAME]
    s_norm, t_norm = normalize_name(s_name), normalize_name(t_name)
    if not s_norm or not t_norm or s_norm == t_norm:
        return None
    pred, unmapped = coerce_predicate(raw.get("predicate"), schema)
    s_type = coerce_type(raw.get("source_type"), schema)[0] if raw.get("source_type") else ""
    t_type = coerce_type(raw.get("target_type"), schema)[0] if raw.get("target_type") else ""
    return {"source": s_name, "source_normalized": s_norm, "source_type": s_type, "predicate": pred,
            "unmapped": unmapped, "target": t_name, "target_normalized": t_norm, "target_type": t_type,
            "evidence": str(raw.get("evidence") or "")[:MAX_EVIDENCE], "confidence": _conf(raw.get("confidence")),
            "source_kind": raw.get("source_kind") or source}


def merge(chunk_results: Iterable[Tuple[int, Dict[str, Any]]], source: str = "llm",
          schema: Optional[Schema] = None) -> Dict[str, Any]:
    """``chunk_results``: ``(chunk_index, {entities, relations})`` per chunk."""
    entities: Dict[Tuple[str, str], Dict[str, Any]] = {}
    relations: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for chunk_index, result in chunk_results or []:
        result = result if isinstance(result, dict) else {}
        for raw in result.get("entities") or []:
            e = normalize_entity(raw, chunk_index, source, schema)
            if e is None:
                continue
            key = (e["normalized"], e["type"])
            cur = entities.get(key)
            if cur is None:
                entities[key] = e
                continue
            if len(e["name"]) > len(cur["name"]):
                cur["name"] = e["name"]
            if len(e["description"]) > len(cur["description"]):
                cur["description"] = e["description"]
            for a in e["aliases"]:
                if a not in cur["aliases"] and len(cur["aliases"]) < _MAX_ALIASES:
                    cur["aliases"].append(a)
            cur["confidence"] = max(cur["confidence"], e["confidence"])
            cur["unmapped"] = cur["unmapped"] and e["unmapped"]
            for m in e["mentions"]:
                if len(cur["mentions"]) < _MAX_MENTIONS:
                    cur["mentions"].append(m)
        for raw in result.get("relations") or []:
            r = normalize_relation(raw, source, schema)
            if r is None:
                continue
            key = (r["source_normalized"], r["source_type"], r["predicate"], r["target_normalized"], r["target_type"])
            cur = relations.get(key)
            if cur is None:
                relations[key] = r
                continue
            cur["confidence"] = max(cur["confidence"], r["confidence"])
            if len(r["evidence"]) > len(cur["evidence"]):
                cur["evidence"] = r["evidence"]
    return resolve({"entities": list(entities.values()), "relations": list(relations.values())})


def resolve(payload: Dict[str, Any]) -> Dict[str, Any]:
    ents = [e for e in (payload or {}).get("entities") or [] if isinstance(e, dict)]
    by_norm: Dict[str, Dict[str, Any]] = {}
    for e in ents:  # a mapped entity wins the name over an unmapped one
        cur = by_norm.get(e["normalized"])
        if cur is None or (cur.get("unmapped") and not e.get("unmapped")):
            by_norm[e["normalized"]] = e
    kept: List[Dict[str, Any]] = []
    dropped = 0
    for r in (payload or {}).get("relations") or []:
        if not isinstance(r, dict):
            continue
        s, t = by_norm.get(r.get("source_normalized")), by_norm.get(r.get("target_normalized"))
        if s is None or t is None:
            dropped += 1
            continue
        r = dict(r, source=s["name"], source_type=s["type"], target=t["name"], target_type=t["type"])
        kept.append(r)
    return {"entities": ents, "relations": kept, "dropped_relations": dropped,
            "unmapped_entities": sorted({e["type"] for e in ents if e.get("unmapped")}),
            "unmapped_predicates": sorted({r["predicate"] for r in kept if r.get("unmapped")})}


def to_graph_rows(payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    ents = [e for e in (payload or {}).get("entities") or [] if not e.get("unmapped")]
    keys = {(e["normalized"], e["type"]) for e in ents}
    rows = [{"name": e["name"], "normalized": e["normalized"], "type": e["type"],
             "description": e.get("description") or "", "aliases": list(e.get("aliases") or []),
             "aliases_text": " ".join(e.get("aliases") or []), "confidence": e.get("confidence", 0.7),
             "source": e.get("source") or "llm", "mentions": list(e.get("mentions") or [])} for e in ents]
    rels = [{k: r.get(k) for k in ("source_normalized", "source_type", "predicate", "target_normalized",
                                   "target_type", "evidence", "confidence", "source_kind")}
            for r in (payload or {}).get("relations") or []
            if not r.get("unmapped") and (r.get("source_normalized"), r.get("source_type")) in keys
            and (r.get("target_normalized"), r.get("target_type")) in keys]
    return rows, rels


def sanitize_draft(payload: Dict[str, Any], schema: Optional[Schema] = None) -> Dict[str, Any]:
    """Re-normalise a draft the UI sent back; mentions are kept as evidence."""
    ents = []
    for raw in (payload or {}).get("entities") or []:
        e = normalize_entity(raw, 0, (raw or {}).get("source") or "user", schema) if isinstance(raw, dict) else None
        if e is not None:
            ents.append(e)
    rels = []
    for raw in (payload or {}).get("relations") or []:
        if isinstance(raw, dict):
            raw = dict(raw, source_kind=raw.get("source_kind") or raw.get("source_kind") or "user")
            r = normalize_relation(raw, "user", schema)
            if r is not None:
                rels.append(r)
    return resolve({"entities": ents, "relations": rels})
