"""Reads and writes process documents and the shared usage log.

Every document is validated before it is stored, and the report is stored with it.
Versions are kept per process concept: only a valid version is active, and invalid
ones are kept so they can be fixed in place. Only active documents ever reach a
pipeline; a template change can make documents stale but never deletes them.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func

from app.process import templates, validation
from app.process.models import ProcessDocument, ProcessUsage

logger = logging.getLogger(__name__)

_PROCESS_ROWS = ProcessUsage.source_type == "process"
_HOW_MAX = 1000


def _session():
    from app.database import SessionLocal

    if SessionLocal is None:
        raise RuntimeError("The process knowledge database is unavailable.")
    return SessionLocal()


def _title(doc: Any, fallback: str = "") -> str:
    if isinstance(doc, dict):
        proc = doc.get("process") if isinstance(doc.get("process"), dict) else {}
        title = proc.get("name") or proc.get("id") or doc.get("title")
        if title:
            return str(title)[:200]
    return (fallback or "Untitled process")[:200]


def _loads(text: Optional[str]) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def to_dict(row: ProcessDocument, content: bool = True) -> Dict[str, Any]:
    report = _loads(row.report) or {}
    out = {"id": row.id, "concept_id": row.concept_id, "version": row.version or 1, "is_active": bool(row.is_active),
           "title": row.title or "", "status": row.status or "invalid", "template_id": row.template_id,
           "template_version": row.template_version, "source": row.source or "upload", "filename": row.filename,
           "created_at": row.created_at.isoformat() if row.created_at else None,
           "updated_at": row.updated_at.isoformat() if row.updated_at else None,
           "summary": report.get("summary", ""), "error_count": len(report.get("errors") or []),
           "warning_count": len(report.get("warnings") or []), "stats": report.get("stats") or {}}
    if content:
        out["content"] = _loads(row.content)
        out["raw"] = row.raw or ""
        out["report"] = report
    return out


def template_for_document(concept_id: Optional[str], classification: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return templates.template_for(concept_id or (classification or {}).get("concept_id"))


# --------------------------------------------------------------------------- writes
def save_document(raw: Any, concept_id: Optional[str] = None, filename: Optional[str] = None, source: str = "upload",
                  template_id: Optional[int] = None, replace_id: Optional[int] = None,
                  classification: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    db = _session()
    try:
        existing = db.get(ProcessDocument, int(replace_id)) if replace_id else None
        if replace_id and existing is None:
            raise LookupError(f"Process document {replace_id} not found.")
        if existing is not None and not concept_id and not classification:
            concept_id = existing.concept_id
        if template_id:
            template = templates.find_template(int(template_id))
            if template is None:
                raise LookupError(f"Template {template_id} not found.")
        else:
            template = template_for_document(concept_id, classification)
        concept_id = concept_id or (classification or {}).get("concept_id")
        report = validation.validate(raw, template, concept_id=concept_id, classification=classification)
        doc = report.get("document")
        if isinstance(raw, (bytes, bytearray)):
            raw_text = bytes(raw).decode("utf-8", errors="replace")
        elif isinstance(raw, (dict, list)):
            raw_text = json.dumps(raw, ensure_ascii=False, indent=2)
        else:
            raw_text = str(raw or "")
        row = existing or ProcessDocument()
        row.concept_id = concept_id
        row.raw = raw_text
        row.content = json.dumps(doc, ensure_ascii=False) if isinstance(doc, dict) else None
        row.report = json.dumps(validation.public_report(report), ensure_ascii=False, default=str)
        row.status = "valid" if report["valid"] else "invalid"
        row.title = _title(doc, filename or (existing.title if existing else ""))
        row.template_id = template.get("id")
        row.template_version = template.get("version")
        row.source = source or "upload"
        if filename:
            row.filename = filename
        row.updated_at = datetime.now(timezone.utc)
        if existing is None:
            db.add(row)
        db.flush()  # the new row must exist before it is excluded as its own predecessor
        if report["valid"] and concept_id:
            prev = (db.query(func.max(ProcessDocument.version))
                    .filter(ProcessDocument.concept_id == concept_id, ProcessDocument.id != row.id,
                            ProcessDocument.status != "invalid").scalar())
            row.version = (prev or 0) + 1
            db.query(ProcessDocument).filter(ProcessDocument.concept_id == concept_id, ProcessDocument.id != row.id,
                                             ProcessDocument.is_active.is_(True)) \
                .update({ProcessDocument.is_active: False}, synchronize_session=False)
            row.is_active = True
        else:
            row.is_active = False
            if not row.version:
                row.version = 1
        db.commit()
        db.refresh(row)
        return {"document": to_dict(row), "report": validation.public_report(report)}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# --------------------------------------------------------------------------- reads
def get_document(document_id: int, content: bool = True) -> Optional[Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return None
    try:
        row = db.get(ProcessDocument, int(document_id))
        return to_dict(row, content) if row is not None else None
    finally:
        db.close()


def get_documents(ids: Iterable[Any], content: bool = True) -> List[Dict[str, Any]]:
    wanted: List[int] = []
    for i in ids or []:
        try:
            wanted.append(int(i))
        except (TypeError, ValueError):
            continue
    if not wanted:
        return []
    db = _session()
    try:
        rows = {r.id: r for r in db.query(ProcessDocument).filter(ProcessDocument.id.in_(wanted))}
        return [to_dict(rows[i], content) for i in wanted if i in rows]
    finally:
        db.close()


def list_documents(concept_id: Optional[str] = None, concept_ids: Optional[Iterable[str]] = None,
                   unfiled: bool = False, content: bool = False) -> List[Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return []
    try:
        q = db.query(ProcessDocument)
        if unfiled:
            q = q.filter(ProcessDocument.concept_id.is_(None))
        elif concept_id:
            q = q.filter(ProcessDocument.concept_id == concept_id)
        elif concept_ids is not None:
            q = q.filter(ProcessDocument.concept_id.in_(list(concept_ids)))
        rows = q.order_by(ProcessDocument.concept_id, ProcessDocument.version.desc(), ProcessDocument.id.desc()).all()
        return [to_dict(r, content) for r in rows]
    finally:
        db.close()


def active_for(concept_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    ids = [c for c in concept_ids or [] if c]
    if not ids:
        return {}
    try:
        db = _session()
    except RuntimeError:
        return {}
    try:
        rows = db.query(ProcessDocument).filter(ProcessDocument.concept_id.in_(ids),
                                                ProcessDocument.is_active.is_(True),
                                                ProcessDocument.status == "valid").all()
        return {r.concept_id: to_dict(r) for r in rows}
    finally:
        db.close()


def activate(document_id: int) -> Dict[str, Any]:
    db = _session()
    try:
        row = db.get(ProcessDocument, int(document_id))
        if row is None:
            raise LookupError(f"Process document {document_id} not found.")
        if row.status != "valid":
            raise ValueError("Only a valid document can be made active — fix it first.")
        if not row.concept_id:
            raise ValueError("File the document under a process before making it active.")
        db.query(ProcessDocument).filter(ProcessDocument.concept_id == row.concept_id, ProcessDocument.id != row.id) \
            .update({ProcessDocument.is_active: False}, synchronize_session=False)
        row.is_active = True
        db.commit()
        db.refresh(row)
        return to_dict(row)
    finally:
        db.close()


def file_document(document_id: int, concept_id: str) -> Dict[str, Any]:
    doc = get_document(document_id)
    if doc is None:
        raise LookupError(f"Process document {document_id} not found.")
    return save_document(doc.get("raw") or doc.get("content") or "", concept_id=concept_id,
                         filename=doc.get("filename"), source=doc.get("source") or "upload", replace_id=document_id)


def _promote_newest(db, concept_id: Optional[str]) -> None:
    if not concept_id:
        return
    if db.query(ProcessDocument).filter(ProcessDocument.concept_id == concept_id,
                                        ProcessDocument.is_active.is_(True)).first():
        return
    newest = (db.query(ProcessDocument).filter(ProcessDocument.concept_id == concept_id,
                                               ProcessDocument.status == "valid")
              .order_by(ProcessDocument.version.desc(), ProcessDocument.id.desc()).first())
    if newest is not None:
        newest.is_active = True


def delete_document(document_id: int, force: bool = False) -> bool:
    db = _session()
    try:
        row = db.get(ProcessDocument, int(document_id))
        if row is None:
            return False
        if not force:
            used = (db.query(ProcessUsage.subject_type, ProcessUsage.subject_name, ProcessUsage.subject_id)
                    .filter(ProcessUsage.document_id == row.id, _PROCESS_ROWS).distinct().all())
            if used:
                names = ", ".join(f"{t} {n or i}" for t, n, i in used[:5])
                raise PermissionError(f"Used by {len(used)} build(s): {names}. Delete with force=true to remove it "
                                      "and its usage history.")
        was_active, concept_id = bool(row.is_active), row.concept_id
        db.query(ProcessUsage).filter(ProcessUsage.document_id == row.id, _PROCESS_ROWS) \
            .delete(synchronize_session=False)
        db.delete(row)
        db.flush()
        if was_active:
            _promote_newest(db, concept_id)
        db.commit()
        return True
    finally:
        db.close()


def count_for_concepts(concept_ids: Iterable[str]) -> int:
    ids = list(concept_ids or [])
    if not ids:
        return 0
    db = _session()
    try:
        return db.query(ProcessDocument).filter(ProcessDocument.concept_id.in_(ids)).count()
    finally:
        db.close()


def delete_for_concepts(concept_ids: Iterable[str]) -> int:
    ids = list(concept_ids or [])
    if not ids:
        return 0
    db = _session()
    try:
        doc_ids = [r[0] for r in db.query(ProcessDocument.id).filter(ProcessDocument.concept_id.in_(ids))]
        if doc_ids:
            db.query(ProcessUsage).filter(ProcessUsage.document_id.in_(doc_ids), _PROCESS_ROWS) \
                .delete(synchronize_session=False)
        n = db.query(ProcessDocument).filter(ProcessDocument.concept_id.in_(ids)).delete(synchronize_session=False)
        db.commit()
        return n
    finally:
        db.close()


def revalidate_all() -> Dict[str, int]:
    counts = {"checked": 0, "valid": 0, "stale": 0, "invalid": 0}
    try:
        db = _session()
    except RuntimeError:
        return counts
    try:
        cache: Dict[Optional[str], Dict[str, Any]] = {}
        touched: set = set()
        for row in db.query(ProcessDocument).all():
            if row.concept_id not in cache:
                cache[row.concept_id] = templates.template_for(row.concept_id)
            template = cache[row.concept_id]
            payload = row.content if row.content else (row.raw or "")
            report = validation.validate(payload, template, concept_id=row.concept_id)
            counts["checked"] += 1
            if report["valid"]:
                row.status = "valid"
            elif row.status == "valid":
                row.status = "stale"
                if row.is_active:
                    row.is_active = False
                    touched.add(row.concept_id)
            elif row.status != "stale":
                row.status = "invalid"
            row.report = json.dumps(validation.public_report(report), ensure_ascii=False, default=str)
            row.template_id, row.template_version = template.get("id"), template.get("version")
            counts[row.status] = counts.get(row.status, 0) + 1
            if row.concept_id:
                touched.add(row.concept_id)
        db.flush()
        for cid in touched:
            _promote_newest(db, cid)
        db.commit()
        return counts
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Process document revalidation failed: %s", exc)
        return counts
    finally:
        db.close()


def documents_by_concept_counts() -> Dict[str, Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return {}
    try:
        out: Dict[str, Dict[str, Any]] = {}
        for row in db.query(ProcessDocument).filter(ProcessDocument.concept_id.isnot(None)).all():
            entry = out.setdefault(row.concept_id, {"total": 0, "valid": 0, "invalid": 0, "stale": 0,
                                                    "active_id": None, "active_version": None, "active_title": None})
            entry["total"] += 1
            if row.status in ("valid", "invalid", "stale"):
                entry[row.status] += 1
            if row.is_active:
                entry.update(active_id=row.id, active_version=row.version, active_title=row.title)
        return out
    finally:
        db.close()


# --------------------------------------------------------------------------- usage
def record_usage(rows: Iterable[Dict[str, Any]], source_type: str = "process") -> int:
    items = [r for r in rows or [] if isinstance(r, dict)]
    if not items:
        return 0
    try:
        db = _session()
    except RuntimeError:
        return 0
    try:
        for r in items:
            db.add(ProcessUsage(document_id=r.get("document_id"), document_version=r.get("document_version"),
                                concept_id=r.get("concept_id"), subject_type=r.get("subject_type") or "agent",
                                subject_id=str(r["subject_id"]) if r.get("subject_id") is not None else None,
                                subject_name=r.get("subject_name"), layer=r.get("layer") or "",
                                element=r.get("element") or "", how=str(r.get("how") or "")[:_HOW_MAX],
                                source_type=r.get("source_type") or source_type or "process"))
        db.commit()
        return len(items)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("Process usage not recorded: %s", exc)
        return 0
    finally:
        db.close()


def _usage_dict(u: ProcessUsage) -> Dict[str, Any]:
    return {"id": u.id, "document_id": u.document_id, "document_version": u.document_version,
            "concept_id": u.concept_id, "subject_type": u.subject_type, "subject_id": u.subject_id,
            "subject_name": u.subject_name, "layer": u.layer, "element": u.element, "how": u.how,
            "source_type": u.source_type, "created_at": u.created_at.isoformat() if u.created_at else None}


def usage(document_id: Optional[int] = None, concept_ids: Optional[Iterable[str]] = None,
          subject_type: Optional[str] = None, subject_id: Optional[str] = None, limit: int = 500,
          source_type: Optional[str] = "process") -> List[Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return []
    try:
        q = db.query(ProcessUsage)
        if source_type is not None:
            q = q.filter(ProcessUsage.source_type == source_type)
        if document_id is not None:
            q = q.filter(ProcessUsage.document_id == int(document_id))
        if concept_ids is not None:
            q = q.filter(ProcessUsage.concept_id.in_(list(concept_ids)))
        if subject_type:
            q = q.filter(ProcessUsage.subject_type == subject_type)
        if subject_id is not None:
            q = q.filter(ProcessUsage.subject_id == str(subject_id))
        rows = q.order_by(ProcessUsage.created_at.desc(), ProcessUsage.id.desc()).limit(int(limit)).all()
        return [_usage_dict(u) for u in rows]
    finally:
        db.close()


def usage_summary(concept_ids: Optional[Iterable[str]] = None) -> Dict[str, Dict[str, Any]]:
    try:
        db = _session()
    except RuntimeError:
        return {}
    try:
        q = db.query(ProcessUsage).filter(_PROCESS_ROWS, ProcessUsage.concept_id.isnot(None))
        if concept_ids is not None:
            q = q.filter(ProcessUsage.concept_id.in_(list(concept_ids)))
        out: Dict[str, Dict[str, Any]] = {}
        seen: Dict[str, Dict[str, set]] = {}
        for u in q.all():
            entry = out.setdefault(u.concept_id, {"agents": 0, "workflows": 0, "last_used": None})
            s = seen.setdefault(u.concept_id, {"agent": set(), "workflow": set()})
            if u.subject_type in s:
                s[u.subject_type].add(u.subject_id or u.subject_name)
            stamp = u.created_at.isoformat() if u.created_at else None
            if stamp and (entry["last_used"] is None or stamp > entry["last_used"]):
                entry["last_used"] = stamp
        for cid, s in seen.items():
            out[cid]["agents"] = len(s["agent"])
            out[cid]["workflows"] = len(s["workflow"])
        return out
    finally:
        db.close()
