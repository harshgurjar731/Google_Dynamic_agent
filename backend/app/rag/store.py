"""SQLite persistence for RAG documents, extraction drafts, library rules and system agents.

Every function opens its own session and returns plain dicts (detached ORM instances
raise on attribute access). Reads return None or empty when the database is
unavailable; writes raise ``RuntimeError("The database is unavailable.")``. System
agents are per workspace: the Default workspace (and calls outside a request) use the
bare key, so registrations made before workspaces existed keep working.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from app.rag.models import ExtractionDraft, ExtractionRule, RagDocument, SystemAgent

logger = logging.getLogger(__name__)

_DOC_FIELDS = ("status", "error", "char_count", "chunk_count", "rules", "trace_id", "filename", "mime_type",
               "ontology_version")
_RULES_MAX = 4000


def _now() -> datetime:
    return datetime.now(timezone.utc)


@contextmanager
def _session(write: bool = False) -> Iterator[Any]:
    from app.database import SessionLocal

    if SessionLocal is None:
        if write:
            raise RuntimeError("The database is unavailable.")
        yield None
        return
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _iso(v: Any) -> Optional[str]:
    return v.isoformat() if v else None


def _document_dict(d: RagDocument) -> Dict[str, Any]:
    return {"id": d.id, "library_id": d.library_id, "provider_doc_id": d.provider_doc_id, "filename": d.filename or "",
            "mime_type": d.mime_type, "status": d.status or "uploaded", "error": d.error,
            "char_count": d.char_count or 0, "chunk_count": d.chunk_count or 0, "rules": d.rules,
            "trace_id": d.trace_id, "ontology_version": d.ontology_version, "created_at": _iso(d.created_at),
            "updated_at": _iso(d.updated_at)}


def _draft_dict(d: ExtractionDraft) -> Dict[str, Any]:
    payload = d.payload if isinstance(d.payload, dict) else {}
    return {"id": d.id, "document_id": d.document_id, "entities": list(payload.get("entities") or []),
            "relations": list(payload.get("relations") or []), "entity_count": d.entity_count or 0,
            "relation_count": d.relation_count or 0, "status": d.status or "pending", "model": d.model,
            "rules": d.rules, "created_at": _iso(d.created_at), "updated_at": _iso(d.updated_at)}


# --------------------------------------------------------------------------- documents
def upsert_document(library_id: str, provider_doc_id: str, filename: str = "", mime_type: Optional[str] = None,
                    rules: Optional[str] = None) -> Dict[str, Any]:
    with _session(write=True) as db:
        row = db.query(RagDocument).filter(RagDocument.library_id == library_id,
                                           RagDocument.provider_doc_id == provider_doc_id).first()
        if row is None:
            row = RagDocument(library_id=library_id, provider_doc_id=provider_doc_id)
            db.add(row)
        row.filename = filename or row.filename or ""
        if mime_type:
            row.mime_type = mime_type
        if rules is not None:
            row.rules = rules
        row.status = "uploaded"
        row.error = None
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _document_dict(row)


def get_document(document_id: int) -> Optional[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return None
        row = db.get(RagDocument, int(document_id))
        return _document_dict(row) if row else None


def list_documents(library_id: Optional[str] = None, status: Optional[str] = None,
                   limit: int = 500) -> List[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return []
        q = db.query(RagDocument)
        if library_id:
            q = q.filter(RagDocument.library_id == library_id)
        if status:
            q = q.filter(RagDocument.status == status)
        rows = q.order_by(RagDocument.created_at.desc(), RagDocument.id.desc()).limit(int(limit)).all()
        return [_document_dict(r) for r in rows]


def update_document(document_id: int, **fields: Any) -> Optional[Dict[str, Any]]:
    with _session(write=True) as db:
        row = db.get(RagDocument, int(document_id))
        if row is None:
            return None
        for k, v in fields.items():
            if k in _DOC_FIELDS:
                setattr(row, k, v)
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _document_dict(row)


def delete_document(document_id: int) -> bool:
    """Deletes the row and its draft; the graph slice is the caller's job."""
    with _session(write=True) as db:
        row = db.get(RagDocument, int(document_id))
        if row is None:
            return False
        db.query(ExtractionDraft).filter(ExtractionDraft.document_id == row.id).delete(synchronize_session=False)
        db.delete(row)
        db.commit()
        return True


def counts_by_library() -> Dict[str, Dict[str, int]]:
    with _session() as db:
        if db is None:
            return {}
        out: Dict[str, Dict[str, int]] = {}
        for lib, status in db.query(RagDocument.library_id, RagDocument.status).all():
            c = out.setdefault(lib, {"documents": 0, "graphed": 0, "failed": 0, "pending": 0})
            c["documents"] += 1
            if status == "graphed":
                c["graphed"] += 1
            elif status in ("failed", "unsupported"):
                c["failed"] += 1
            else:
                c["pending"] += 1
        return out


# --------------------------------------------------------------------------- drafts
def save_draft(document_id: int, payload: Dict[str, Any], model: Optional[str] = None, rules: Optional[str] = None,
               status: str = "pending") -> Dict[str, Any]:
    payload = {"entities": list((payload or {}).get("entities") or []),
               "relations": list((payload or {}).get("relations") or [])}
    with _session(write=True) as db:
        row = db.query(ExtractionDraft).filter(ExtractionDraft.document_id == int(document_id)).first()
        if row is None:
            row = ExtractionDraft(document_id=int(document_id))
            db.add(row)
        row.payload = payload
        row.entity_count = len(payload["entities"])
        row.relation_count = len(payload["relations"])
        row.status = status
        if model is not None:
            row.model = model
        if rules is not None:
            row.rules = rules
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _draft_dict(row)


def get_draft(document_id: int) -> Optional[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return None
        row = db.query(ExtractionDraft).filter(ExtractionDraft.document_id == int(document_id)).first()
        return _draft_dict(row) if row else None


def set_draft_status(document_id: int, status: str) -> bool:
    with _session(write=True) as db:
        row = db.query(ExtractionDraft).filter(ExtractionDraft.document_id == int(document_id)).first()
        if row is None:
            return False
        row.status = status
        row.updated_at = _now()
        db.commit()
        return True


# --------------------------------------------------------------------------- rules
def get_rules(library_id: str) -> str:
    with _session() as db:
        if db is None:
            return ""
        row = db.get(ExtractionRule, library_id)
        return (row.rules or "") if row else ""


def set_rules(library_id: str, rules: Optional[str]) -> str:
    text = (rules or "").strip()[:_RULES_MAX]
    with _session(write=True) as db:
        row = db.get(ExtractionRule, library_id)
        if row is None:
            row = ExtractionRule(library_id=library_id)
            db.add(row)
        row.rules = text
        row.updated_at = _now()
        db.commit()
        return text


# --------------------------------------------------------------------------- system agents
def _system_key(key: str) -> str:
    from app.auth.context import current_workspace_id

    ws = current_workspace_id()
    if not ws:
        return key
    try:
        from app.auth.scoping import default_workspace_id

        if ws == default_workspace_id():
            return key
    except Exception:  # noqa: BLE001
        pass
    return f"{key}@{ws}"


def _agent_dict(row: SystemAgent) -> Dict[str, Any]:
    return {"key": row.key, "agent_id": row.agent_id, "name": row.name, "model": row.model,
            "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at)}


def get_system_agent(key: str) -> Optional[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return None
        row = db.get(SystemAgent, _system_key(key))
        return _agent_dict(row) if row else None


def set_system_agent(key: str, agent_id: str, name: Optional[str] = None,
                     model: Optional[str] = None) -> Dict[str, Any]:
    with _session(write=True) as db:
        k = _system_key(key)
        row = db.get(SystemAgent, k)
        if row is None:
            row = SystemAgent(key=k, agent_id=agent_id)
            db.add(row)
        row.agent_id, row.name, row.model = agent_id, name, model
        row.updated_at = _now()
        db.commit()
        db.refresh(row)
        return _agent_dict(row)


def system_agent_ids() -> List[str]:
    """Every protected agent id, across all workspaces."""
    from app.auth.context import unscoped

    with unscoped(), _session() as db:
        if db is None:
            return []
        return [r[0] for r in db.query(SystemAgent.agent_id).all() if r[0]]


def clear_system_agent(key: str) -> bool:
    with _session(write=True) as db:
        row = db.get(SystemAgent, _system_key(key))
        if row is None:
            return False
        db.delete(row)
        db.commit()
        return True
