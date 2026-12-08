"""CRUD for knowledge items, sources and usage.

Validates and normalises every item, counts build outcomes, and runs the additive boot
migration that copies legacy ``industry_knowledge`` rows (the old table stays).
Knowledge improves a build, it never makes one possible: reads degrade to ``[]`` or
None without a database; writes raise ``KnowledgeError``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from contextlib import contextmanager
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence

from app.knowledge.models import KnowledgeItem, KnowledgeSource

logger = logging.getLogger(__name__)

KINDS = ("reference", "guidance")
REFERENCE_CATEGORIES = ("regulation", "standard", "business_rule", "metric", "risk", "process", "definition")
INDUSTRY_CATEGORIES = REFERENCE_CATEGORIES
LEGACY_REFERENCE_CATEGORIES = {"glossary": "definition", "best_practice": "business_rule"}
GUIDANCE_CATEGORIES = ("archetype", "agent_design", "instruction_style", "workflow_pattern", "tool_connector",
                       "governance", "model_choice", "naming", "data_handling", "anti_pattern", "best_practice")
STRENGTHS = ("must", "should", "may", "avoid")
AUDIENCES = ("builder", "runtime", "both")
SUBJECTS = ("agent", "workflow", "both")
STATUSES = ("proposed", "active", "retired", "conflicting")
CONDITION_OPS = ("eq", "ne", "in", "not_in", "exists", "contains")
UNHELPFUL_ROLLBACKS = 3


class KnowledgeError(ValueError):
    """A knowledge change that cannot be made, with a message for the user."""


@contextmanager
def _session() -> Iterator[Any]:
    try:
        from app.database import SessionLocal
    except Exception:  # noqa: BLE001
        SessionLocal = None
    if SessionLocal is None:
        yield None
        return
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _loads(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> Optional[str]:
    if value in (None, "", [], {}):
        return None
    return json.dumps(value, ensure_ascii=False)


def content_hash(title: str, body: str) -> str:
    text = re.sub(r"\s+", " ", f"{title or ''} {body or ''}".lower()).strip()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def normalise_jurisdiction(value: Any) -> str:
    v = str(value or "").strip()
    if not v or v.lower() in ("global", "all", "worldwide", "world", "international", "any", "none"):
        return "global"
    return v.upper()[:24]


def to_dict(item: KnowledgeItem, embedding: bool = False) -> Dict[str, Any]:
    out = {"id": item.id, "kind": item.kind, "category": item.category or "", "concept_id": item.concept_id,
           "title": item.title, "body": item.body or "", "tags": _loads(item.tags, []),
           "audience": item.audience or "builder", "subject": item.subject or "both", "strength": item.strength,
           "conditions": _loads(item.conditions, []), "effect": _loads(item.effect, {}),
           "layers": _loads(item.layers, []), "rationale": item.rationale or "", "status": item.status,
           "confidence": item.confidence if item.confidence is not None else 1.0, "origin": item.origin,
           "source_id": item.source_id, "source_ref": _loads(item.source_ref, None), "as_of": item.as_of,
           "jurisdiction": item.jurisdiction, "content_hash": item.content_hash,
           "stats": {"used": item.used or 0, "accepted_builds": item.accepted_builds or 0,
                     "rolled_back_builds": item.rolled_back_builds or 0},
           "has_embedding": bool(item.embedding),
           "created_at": item.created_at.isoformat() if item.created_at else None,
           "updated_at": item.updated_at.isoformat() if item.updated_at else None}
    if embedding:
        out["embedding"] = _loads(item.embedding, None)
    return out


def _concept_exists(concept_id: str) -> bool:
    try:
        from app.catalog import store as cstore

        return cstore.get_concept(concept_id) is not None
    except Exception:  # noqa: BLE001
        return False


def normalise(data: Dict[str, Any], partial: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    kind = data.get("kind")
    if kind is not None or not partial:
        if kind not in KINDS:
            raise KnowledgeError(f"kind must be one of {', '.join(KINDS)}.")
        out["kind"] = kind
    kind = out.get("kind") or data.get("_current_kind")
    if "category" in data or not partial:
        cat = str(data.get("category") or "").strip().lower()
        if kind == "reference":
            cat = LEGACY_REFERENCE_CATEGORIES.get(cat, cat) or "definition"
            allowed = REFERENCE_CATEGORIES
        else:
            cat = cat or "best_practice"
            allowed = GUIDANCE_CATEGORIES
        if cat not in allowed:
            raise KnowledgeError(f"category '{cat}' is not valid for {kind}; use one of {', '.join(allowed)}.")
        out["category"] = cat
    for key in ("title", "body"):
        if key in data or not partial:
            out[key] = str(data.get(key) or "").strip()
    if not partial and (not out.get("title") or not out.get("body")):
        raise KnowledgeError("title and body are both required.")
    if partial and (("title" in out and not out["title"]) or ("body" in out and not out["body"])):
        raise KnowledgeError("title and body are both required.")
    if kind == "reference":
        out["audience"] = "builder"
        if "jurisdiction" in data or not partial:
            out["jurisdiction"] = normalise_jurisdiction(data.get("jurisdiction"))
    else:
        if "audience" in data or not partial:
            aud = data.get("audience") or "builder"
            if aud not in AUDIENCES:
                raise KnowledgeError(f"audience must be one of {', '.join(AUDIENCES)}.")
            out["audience"] = aud
        if not partial:
            out["jurisdiction"] = None
    if "subject" in data or not partial:
        subj = data.get("subject") or "both"
        if subj not in SUBJECTS:
            raise KnowledgeError(f"subject must be one of {', '.join(SUBJECTS)}.")
        out["subject"] = subj
    if "strength" in data or not partial:
        strength = data.get("strength")
        if kind == "guidance":
            strength = strength or "should"
            if strength not in STRENGTHS:
                raise KnowledgeError(f"strength must be one of {', '.join(STRENGTHS)}.")
        elif strength is not None and strength not in STRENGTHS:
            raise KnowledgeError(f"strength must be one of {', '.join(STRENGTHS)}.")
        out["strength"] = strength
    if "conditions" in data or not partial:
        conds = data.get("conditions") or []
        if not isinstance(conds, list):
            raise KnowledgeError("conditions must be a list of {attribute, op, value}.")
        for c in conds:
            if not isinstance(c, dict) or not c.get("attribute") or c.get("op") not in CONDITION_OPS:
                raise KnowledgeError(f"Each condition needs an attribute and an op ({', '.join(CONDITION_OPS)}).")
        out["conditions"] = conds
    if "effect" in data or not partial:
        eff = data.get("effect") or {}
        if not isinstance(eff, dict):
            raise KnowledgeError("effect must be an object.")
        out["effect"] = eff
    if "tags" in data or not partial:
        tags = data.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",")]
        out["tags"] = [str(t).strip() for t in tags if str(t).strip()]
    if "layers" in data or not partial:
        layers = data.get("layers") or []
        out["layers"] = [str(l) for l in layers] if isinstance(layers, list) else []
    if "concept_id" in data or not partial:
        cid = data.get("concept_id") or None
        if cid and not _concept_exists(cid):
            raise KnowledgeError(f"Concept '{cid}' does not exist.")
        out["concept_id"] = cid
    for key in ("rationale", "as_of", "origin", "source_id", "source_ref", "confidence", "status", "legacy_id"):
        if key in data:
            out[key] = data[key]
    if "status" in out and out["status"] not in STATUSES:
        raise KnowledgeError(f"status must be one of {', '.join(STATUSES)}.")
    return out


def _apply(row: KnowledgeItem, values: Dict[str, Any]) -> None:
    for key, val in values.items():
        if key in ("tags", "conditions", "layers"):
            setattr(row, key, json.dumps(val or [], ensure_ascii=False))
        elif key == "effect":
            setattr(row, key, json.dumps(val or {}, ensure_ascii=False))
        elif key == "source_ref":
            setattr(row, key, _dumps(val))
        elif hasattr(row, key):
            setattr(row, key, val)


# --------------------------------------------------------------------------- items
def create_item(data: Dict[str, Any]) -> Dict[str, Any]:
    values = normalise(data)
    with _session() as db:
        if db is None:
            raise KnowledgeError("The platform database is not available.")
        row = KnowledgeItem(kind=values["kind"], title=values["title"])
        _apply(row, values)
        row.status = values.get("status") or "active"
        row.origin = values.get("origin") or "user"
        row.content_hash = content_hash(row.title, row.body)
        db.add(row)
        db.commit()
        db.refresh(row)
        return to_dict(row)


def update_item(item_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    with _session() as db:
        if db is None:
            raise KnowledgeError("The platform database is not available.")
        row = db.get(KnowledgeItem, int(item_id))
        if row is None:
            raise KnowledgeError(f"Knowledge item {item_id} not found.")
        values = normalise({**data, "_current_kind": row.kind}, partial=True)
        if "category" not in data and "kind" in values and values["kind"] != row.kind:
            values["category"] = normalise({"kind": values["kind"], "title": "x", "body": "x"})["category"]
        before = content_hash(row.title, row.body)
        _apply(row, values)
        after = content_hash(row.title, row.body)
        if after != before:
            row.content_hash = after
            row.embedding = None
        db.commit()
        db.refresh(row)
        return to_dict(row)


def upsert_item(data: Dict[str, Any], key: Sequence[str] = ("concept_id", "title", "kind")) -> Dict[str, Any]:
    with _session() as db:
        if db is None:
            raise KnowledgeError("The platform database is not available.")
        q = db.query(KnowledgeItem)
        for k in key:
            q = q.filter(getattr(KnowledgeItem, k) == data.get(k))
        row = q.first()
        existing_id = row.id if row is not None else None
    if existing_id is None:
        return create_item(data)
    return update_item(existing_id, {k: v for k, v in data.items() if k != "kind"})


def get_item(item_id: int, embedding: bool = False) -> Optional[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return None
        row = db.get(KnowledgeItem, int(item_id))
        return to_dict(row, embedding) if row is not None else None


def list_items(kind: Optional[str] = None, category: Optional[str] = None, concept_id: Optional[str] = None,
               status: Optional[str] = None, statuses: Optional[Iterable[str]] = None,
               audiences: Optional[Iterable[str]] = None, source_id: Optional[int] = None,
               ids: Optional[Iterable[int]] = None, embedding: bool = False, limit: int = 5000) -> List[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return []
        try:
            q = db.query(KnowledgeItem)
            if kind:
                q = q.filter(KnowledgeItem.kind == kind)
            if category:
                q = q.filter(KnowledgeItem.category == category)
            if concept_id:
                q = q.filter(KnowledgeItem.concept_id == concept_id)
            if status:
                q = q.filter(KnowledgeItem.status == status)
            if statuses:
                q = q.filter(KnowledgeItem.status.in_(list(statuses)))
            if audiences:
                q = q.filter(KnowledgeItem.audience.in_(list(audiences)))
            if source_id is not None:
                q = q.filter(KnowledgeItem.source_id == source_id)
            if ids is not None:
                q = q.filter(KnowledgeItem.id.in_([int(i) for i in ids]))
            rows = q.order_by(KnowledgeItem.concept_id, KnowledgeItem.title).limit(limit).all()
            return [to_dict(r, embedding) for r in rows]
        except Exception as exc:  # noqa: BLE001
            logger.debug("list_items failed: %s", exc)
            return []


def delete_item(item_id: int) -> bool:
    with _session() as db:
        if db is None:
            return False
        n = db.query(KnowledgeItem).filter(KnowledgeItem.id == int(item_id)).delete()
        db.commit()
        return bool(n)


def set_status(item_id: int, status: str, rationale: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if status not in STATUSES:
        raise KnowledgeError(f"status must be one of {', '.join(STATUSES)}.")
    with _session() as db:
        if db is None:
            return None
        row = db.get(KnowledgeItem, int(item_id))
        if row is None:
            return None
        row.status = status
        if rationale is not None:
            row.rationale = rationale
        db.commit()
        db.refresh(row)
        return to_dict(row)


def set_embedding(item_id: int, vector: List[float]) -> None:
    with _session() as db:
        if db is None:
            return
        row = db.get(KnowledgeItem, int(item_id))
        if row is not None:
            row.embedding = json.dumps([round(float(v), 6) for v in vector])
            db.commit()


def bump_stats(ids: Iterable[int], field: str) -> None:
    ids = [int(i) for i in ids or []]
    if not ids or field not in ("used", "accepted_builds", "rolled_back_builds"):
        return
    with _session() as db:
        if db is None:
            return
        try:
            for row in db.query(KnowledgeItem).filter(KnowledgeItem.id.in_(ids)).all():
                setattr(row, field, (getattr(row, field) or 0) + 1)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.debug("bump_stats failed: %s", exc)


def record_outcome(ids: Iterable[int], accepted: bool) -> List[int]:
    ids = [int(i) for i in ids or []]
    bump_stats(ids, "accepted_builds" if accepted else "rolled_back_builds")
    flagged: List[int] = []
    if accepted or not ids:
        return flagged
    with _session() as db:
        if db is None:
            return flagged
        for row in db.query(KnowledgeItem).filter(KnowledgeItem.id.in_(ids)).all():
            rb, ok = row.rolled_back_builds or 0, row.accepted_builds or 0
            if row.status == "active" and rb >= UNHELPFUL_ROLLBACKS and rb > ok:
                row.status = "proposed"
                row.rationale = f"Flagged for review: {rb} builds that used it were rolled back."
                flagged.append(row.id)
        db.commit()
    return flagged


def counts() -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    with _session() as db:
        if db is None:
            return out
        try:
            from sqlalchemy import func

            for kind, status, n in db.query(KnowledgeItem.kind, KnowledgeItem.status, func.count()) \
                    .group_by(KnowledgeItem.kind, KnowledgeItem.status).all():
                out.setdefault(kind, {})[status] = n
        except Exception:  # noqa: BLE001
            pass
    return out


def has_active_guidance() -> bool:
    with _session() as db:
        if db is None:
            return False
        try:
            return db.query(KnowledgeItem.id).filter(KnowledgeItem.kind == "guidance",
                                                     KnowledgeItem.status == "active").first() is not None
        except Exception:  # noqa: BLE001
            return False


def has_active_industry() -> bool:
    with _session() as db:
        if db is None:
            return False
        try:
            return db.query(KnowledgeItem.id).filter(KnowledgeItem.kind == "reference",
                                                     KnowledgeItem.status == "active").first() is not None
        except Exception:  # noqa: BLE001
            return False


def industry_counts_by_concept() -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    with _session() as db:
        if db is None:
            return out
        try:
            from sqlalchemy import func

            for cid, status, n in db.query(KnowledgeItem.concept_id, KnowledgeItem.status, func.count()) \
                    .filter(KnowledgeItem.kind == "reference") \
                    .group_by(KnowledgeItem.concept_id, KnowledgeItem.status).all():
                out.setdefault(cid or "", {})[status] = n
        except Exception:  # noqa: BLE001
            pass
    return out


# --------------------------------------------------------------------------- sources
def _source_dict(s: KnowledgeSource, text: bool = False) -> Dict[str, Any]:
    out = {"id": s.id, "title": s.title or "", "source_type": s.source_type, "filename": s.filename, "url": s.url,
           "library_id": s.library_id, "document_id": s.document_id, "concept_id": s.concept_id,
           "purpose": s.purpose or "guidance", "status": s.status, "message": s.message or "",
           "item_count": s.item_count or 0, "version": s.version or 1,
           "extraction_seconds": s.extraction_seconds,
           "created_at": s.created_at.isoformat() if s.created_at else None,
           "updated_at": s.updated_at.isoformat() if s.updated_at else None,
           "chars": len(s.text or "")}
    if text:
        out["text"] = s.text or ""
    return out


def create_source(data: Dict[str, Any]) -> Dict[str, Any]:
    with _session() as db:
        if db is None:
            raise KnowledgeError("The platform database is not available.")
        row = KnowledgeSource(**{k: v for k, v in data.items() if hasattr(KnowledgeSource, k) and k != "id"})
        db.add(row)
        db.commit()
        db.refresh(row)
        return _source_dict(row)


def update_source(source_id: int, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return None
        row = db.get(KnowledgeSource, int(source_id))
        if row is None:
            return None
        for k, v in data.items():
            if hasattr(row, k) and k != "id":
                setattr(row, k, v)
        db.commit()
        db.refresh(row)
        return _source_dict(row)


def get_source(source_id: int, text: bool = False) -> Optional[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return None
        row = db.get(KnowledgeSource, int(source_id))
        return _source_dict(row, text) if row is not None else None


def list_sources(purpose: Optional[str] = None) -> List[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return []
        try:
            q = db.query(KnowledgeSource)
            if purpose == "industry":
                q = q.filter(KnowledgeSource.purpose == "industry")
            elif purpose == "guidance":
                q = q.filter((KnowledgeSource.purpose == "guidance") | (KnowledgeSource.purpose.is_(None)))
            return [_source_dict(s) for s in q.order_by(KnowledgeSource.created_at.desc()).all()]
        except Exception:  # noqa: BLE001
            return []


def delete_source(source_id: int, items: bool = True) -> bool:
    with _session() as db:
        if db is None:
            return False
        if items:
            db.query(KnowledgeItem).filter(KnowledgeItem.source_id == int(source_id)).delete()
        n = db.query(KnowledgeSource).filter(KnowledgeSource.id == int(source_id)).delete()
        db.commit()
        return bool(n)


# --------------------------------------------------------------------------- usage
def record_usage(rows: List[Dict[str, Any]], source_type: str = "guidance") -> int:
    try:
        from app.process import store as pstore

        return pstore.record_usage(rows, source_type=source_type)
    except Exception as exc:  # noqa: BLE001
        logger.debug("knowledge usage not recorded: %s", exc)
        return 0


# --------------------------------------------------------------------------- migration
def _columns(db: Any, table: str) -> List[str]:
    from sqlalchemy import inspect

    try:
        return [c["name"] for c in inspect(db.get_bind()).get_columns(table)]
    except Exception:  # noqa: BLE001
        return []


def _industry_migration(db: Any, text: Any) -> None:
    if "jurisdiction" not in _columns(db, "knowledge_items"):
        db.execute(text("ALTER TABLE knowledge_items ADD COLUMN jurisdiction VARCHAR DEFAULT 'global'"))
    if "purpose" not in _columns(db, "knowledge_sources"):
        db.execute(text("ALTER TABLE knowledge_sources ADD COLUMN purpose VARCHAR DEFAULT 'guidance'"))
    db.execute(text("UPDATE knowledge_items SET audience='builder' WHERE kind='reference' AND audience != 'builder'"))
    db.execute(text("UPDATE knowledge_items SET jurisdiction='global' WHERE kind='reference' AND "
                    "(jurisdiction IS NULL OR jurisdiction='')"))
    for old, new in LEGACY_REFERENCE_CATEGORIES.items():
        db.execute(text("UPDATE knowledge_items SET category=:new WHERE kind='reference' AND category=:old"),
                   {"new": new, "old": old})
    db.commit()


def ensure_schema() -> Dict[str, int]:
    from sqlalchemy import text

    out = {"copied": 0}
    with _session() as db:
        if db is None:
            return out
        try:
            _industry_migration(db, text)
            cols = _columns(db, "process_usage")
            if cols and "source_type" not in cols:
                db.execute(text("ALTER TABLE process_usage ADD COLUMN source_type VARCHAR NOT NULL DEFAULT 'process'"))
                db.commit()
            if not _columns(db, "industry_knowledge"):
                return out
            done = {r[0] for r in db.query(KnowledgeItem.legacy_id).filter(KnowledgeItem.legacy_id.isnot(None)).all()}
            rows = db.execute(text("SELECT id, concept_id, kind, title, body, tags, as_of, source FROM "
                                   "industry_knowledge")).fetchall()
            for r in rows:
                legacy = f"industry_knowledge:{r[0]}"
                if legacy in done:
                    continue
                tags = _loads(r[5], [])
                origin = "seed" if r[7] == "seed" else "migrated"
                if r[2] == "best_practice":
                    item = KnowledgeItem(kind="guidance", category="best_practice", strength="should",
                                         audience="both", jurisdiction=None)
                else:
                    item = KnowledgeItem(kind="reference",
                                         category=LEGACY_REFERENCE_CATEGORIES.get(r[2], r[2])
                                         if LEGACY_REFERENCE_CATEGORIES.get(r[2], r[2]) in REFERENCE_CATEGORIES
                                         else "definition", audience="builder", jurisdiction="global")
                item.concept_id, item.title, item.body = r[1], r[3], r[4] or ""
                item.tags = json.dumps(tags if isinstance(tags, list) else [])
                item.as_of, item.origin, item.status, item.legacy_id = r[6], origin, "active", legacy
                item.content_hash = content_hash(item.title, item.body)
                db.add(item)
                out["copied"] += 1
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning("Knowledge migration skipped: %s", exc)
    return out
