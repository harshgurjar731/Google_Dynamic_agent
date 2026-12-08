"""A library's content schema (entity types, predicates, extraction prompt) and its approval lifecycle.

Each library has at most one approved version and one draft. Approving supersedes the
previous version and never overwrites it. TitleCase type names stop "supplier" and
"Supplier" becoming two node identities. Predicate endpoint types are advisory only:
enforcing them would drop true relations the author did not anticipate. Stale
documents are reported, never auto-fixed (re-extraction costs a call per chunk).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from app.rag.models import LibraryOntology, RagDocument

_MAX_TYPES = 40
_MAX_PREDICATES = 60
_DESC_MAX = 400
_EXAMPLES_MAX = 5
_EXAMPLE_CHARS = 120


def _session(write: bool = False):
    from app.database import SessionLocal

    if SessionLocal is None:
        if write:
            raise RuntimeError("The database is unavailable.")
        return None
    return SessionLocal()


def _json(v: Any, default: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return default
    return v if v is not None else default


def _to_dict(row: LibraryOntology) -> Dict[str, Any]:
    return {"id": row.id, "library_id": row.library_id, "version": row.version, "status": row.status,
            "summary": row.summary or "", "entity_types": _json(row.entity_types, []),
            "predicates": _json(row.predicates, []), "prompt": row.prompt or "",
            "source_document_ids": _json(row.source_document_ids, []), "model": row.model,
            "approved_at": row.approved_at.isoformat() if row.approved_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None}


def _type_name(value: Any) -> str:
    words = re.sub(r"[^A-Za-z0-9 ]+", " ", str(value or "")).split()
    return "".join(w[:1].upper() + w[1:] for w in words)[:80]


def _predicate_name(value: Any) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value or ""))
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:60]


def _clean_types(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for item in raw or []:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = _type_name(item.get("name"))
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        examples = [str(e)[:_EXAMPLE_CHARS] for e in (item.get("examples") or []) if str(e).strip()][:_EXAMPLES_MAX]
        out.append({"name": name, "description": str(item.get("description") or "")[:_DESC_MAX],
                    "examples": examples})
        if len(out) >= _MAX_TYPES:
            break
    return out


def _clean_type_list(raw: Any) -> List[str]:
    out: List[str] = []
    for t in raw if isinstance(raw, list) else ([raw] if raw else []):
        name = _type_name(t)
        if name and name.lower() not in {x.lower() for x in out}:
            out.append(name)
    return out


def _clean_predicates(raw: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for item in raw or []:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = _predicate_name(item.get("name"))
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "description": str(item.get("description") or "")[:_DESC_MAX],
                    "source_types": _clean_type_list(item.get("source_types")),
                    "target_types": _clean_type_list(item.get("target_types"))})
        if len(out) >= _MAX_PREDICATES:
            break
    return out


# --------------------------------------------------------------------------- reads
def _one(library_id: str, status: str) -> Optional[Dict[str, Any]]:
    db = _session()
    if db is None:
        return None
    try:
        row = (db.query(LibraryOntology).filter(LibraryOntology.library_id == library_id,
                                                LibraryOntology.status == status)
               .order_by(LibraryOntology.version.desc()).first())
        return _to_dict(row) if row else None
    finally:
        db.close()


def get_approved(library_id: str) -> Optional[Dict[str, Any]]:
    return _one(library_id, "approved")


def get_draft(library_id: str) -> Optional[Dict[str, Any]]:
    return _one(library_id, "draft")


def history(library_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    db = _session()
    if db is None:
        return []
    try:
        rows = (db.query(LibraryOntology).filter(LibraryOntology.library_id == library_id)
                .order_by(LibraryOntology.version.desc()).limit(int(limit)).all())
        return [_to_dict(r) for r in rows]
    finally:
        db.close()


def type_names(library_id: str) -> List[str]:
    o = get_approved(library_id)
    return [t["name"] for t in (o or {}).get("entity_types") or []]


def predicate_names(library_id: str) -> List[str]:
    o = get_approved(library_id)
    return [p["name"] for p in (o or {}).get("predicates") or []]


def stale_documents(library_id: str) -> List[Dict[str, Any]]:
    approved = get_approved(library_id)
    if not approved:
        return []
    db = _session()
    if db is None:
        return []
    try:
        rows = db.query(RagDocument).filter(RagDocument.library_id == library_id, RagDocument.status == "graphed").all()
        return [{"id": r.id, "filename": r.filename, "ontology_version": r.ontology_version}
                for r in rows if r.ontology_version != approved["version"]]
    finally:
        db.close()


# --------------------------------------------------------------------------- writes
def save_draft(library_id: str, entity_types: Any, predicates: Any = None, prompt: Optional[str] = None,
               summary: Optional[str] = None, source_document_ids: Optional[Iterable[Any]] = None,
               model: Optional[str] = None) -> Dict[str, Any]:
    db = _session(write=True)
    try:
        row = db.query(LibraryOntology).filter(LibraryOntology.library_id == library_id,
                                               LibraryOntology.status == "draft").first()
        if row is None:
            top = (db.query(LibraryOntology.version).filter(LibraryOntology.library_id == library_id)
                   .order_by(LibraryOntology.version.desc()).first())
            row = LibraryOntology(library_id=library_id, version=(top[0] if top else 0) + 1, status="draft")
            db.add(row)
        row.entity_types = _clean_types(entity_types)
        row.predicates = _clean_predicates(predicates)
        row.prompt = (prompt or "").strip()[:4000] or None
        row.summary = (summary or "").strip()[:2000] or None
        row.source_document_ids = list(source_document_ids) if source_document_ids is not None else None
        row.model = model
        row.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(row)
        return _to_dict(row)
    finally:
        db.close()


def approve(library_id: str) -> Dict[str, Any]:
    db = _session(write=True)
    try:
        draft = db.query(LibraryOntology).filter(LibraryOntology.library_id == library_id,
                                                 LibraryOntology.status == "draft").first()
        if draft is None:
            raise ValueError("This library has no draft ontology to approve.")
        if not _json(draft.entity_types, []):
            raise ValueError("An ontology needs at least one entity type.")
        db.query(LibraryOntology).filter(LibraryOntology.library_id == library_id,
                                         LibraryOntology.status == "approved") \
            .update({LibraryOntology.status: "superseded"}, synchronize_session=False)
        draft.status = "approved"
        draft.approved_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(draft)
        return _to_dict(draft)
    finally:
        db.close()


def discard_draft(library_id: str) -> bool:
    db = _session(write=True)
    try:
        n = db.query(LibraryOntology).filter(LibraryOntology.library_id == library_id,
                                             LibraryOntology.status == "draft").delete(synchronize_session=False)
        db.commit()
        return bool(n)
    finally:
        db.close()


def delete_for_library(library_id: str) -> int:
    db = _session(write=True)
    try:
        n = db.query(LibraryOntology).filter(LibraryOntology.library_id == library_id) \
            .delete(synchronize_session=False)
        db.commit()
        return n
    finally:
        db.close()
