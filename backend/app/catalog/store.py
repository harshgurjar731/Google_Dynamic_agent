"""Reads and writes the catalog.

Schemes, concepts (with computed depth and level names), annotation triples,
vocabulary CRUD with closed-scheme protection and safe deletes, cross-scheme
process-to-domain links, and the "one tree" helpers that join the domain and process
hierarchies. Each function opens its own session; reads degrade to empty results and
writes raise ``VocabularyError`` with user-facing messages.

``expand`` goes both ways (descendants and ancestors): without the ancestors,
lending-wide agents silently stopped being offered for mortgage goals.
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from typing import Any, Dict, Iterable, Iterator, List, Optional, Set

from sqlalchemy import text

from app.catalog.models import Annotation, Concept, ConceptLink, ConceptScheme
from app.catalog.vocab import CLOSED_SCHEMES, ConceptLinkPredicate, Predicate, SubjectType

logger = logging.getLogger(__name__)

DOMAIN_LEVEL_NAMES = ("industry", "domain", "subdomain")
PROCESS_LEVEL_NAMES = ("process", "subprocess")


class VocabularyError(Exception):
    """A vocabulary change that cannot be made, with a message for the user."""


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


def _loads(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value:
        import json

        try:
            v = json.loads(value)
            return v if isinstance(v, list) else []
        except ValueError:
            return []
    return []


def level_name(scheme: str, level: int) -> str:
    if scheme == "domain":
        return DOMAIN_LEVEL_NAMES[min(level, 2)]
    if scheme == "process":
        return PROCESS_LEVEL_NAMES[min(level, 1)]
    return "concept"


def _concept_dict(c: Concept, level: Optional[int] = None) -> Dict[str, Any]:
    out = {"id": c.id, "scheme_id": c.scheme_id, "parent_id": c.parent_id, "label": c.label,
           "definition": c.definition or "", "synonyms": _loads(c.synonyms)}
    if level is not None:
        out["level"] = level
        out["level_name"] = level_name(c.scheme_id, level)
    return out


# --------------------------------------------------------------------------- reads
def list_schemes() -> List[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return []
        try:
            return [{"id": s.id, "label": s.label, "description": s.description or "",
                     "closed": s.id in CLOSED_SCHEMES}
                    for s in db.query(ConceptScheme).order_by(ConceptScheme.id).all()]
        except Exception as exc:  # noqa: BLE001
            logger.debug("list_schemes failed: %s", exc)
            return []


def list_concepts(scheme_id: Optional[str] = None) -> List[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return []
        try:
            q = db.query(Concept)
            if scheme_id:
                q = q.filter(Concept.scheme_id == scheme_id)
            rows = q.order_by(Concept.id).all()
            parents = {c.id: c.parent_id for c in (rows if scheme_id is None else db.query(Concept).all())}
        except Exception as exc:  # noqa: BLE001
            logger.debug("list_concepts failed: %s", exc)
            return []
    out = []
    for c in rows:
        level, cur, guard = 0, c.parent_id, 0
        while cur and guard < 16:
            level += 1
            cur = parents.get(cur)
            guard += 1
        out.append(_concept_dict(c, level))
    return out


def get_concept(concept_id: str) -> Optional[Dict[str, Any]]:
    with _session() as db:
        if db is None or not concept_id:
            return None
        try:
            c = db.get(Concept, concept_id)
            if c is None:
                return None
            level, cur, guard = 0, c.parent_id, 0
            while cur and guard < 16:
                p = db.get(Concept, cur)
                if p is None:
                    break
                level += 1
                cur = p.parent_id
                guard += 1
            return _concept_dict(c, level)
        except Exception as exc:  # noqa: BLE001
            logger.debug("get_concept failed: %s", exc)
            return None


def _known(db: Any, ids: Iterable[str]) -> Set[str]:
    ids = [i for i in ids if i]
    if not ids:
        return set()
    return {r[0] for r in db.query(Concept.id).filter(Concept.id.in_(ids)).all()}


def known_ids(ids: Iterable[str]) -> Set[str]:
    with _session() as db:
        if db is None:
            return set()
        try:
            return _known(db, list(ids))
        except Exception:  # noqa: BLE001
            return set()


# --------------------------------------------------------------------------- hierarchy
_DESC_SQL = text("""
WITH RECURSIVE sub(id) AS (
    SELECT id FROM ontology_concepts WHERE id = :root
    UNION
    SELECT c.id FROM ontology_concepts c JOIN sub ON c.parent_id = sub.id
)
SELECT id FROM sub
""")

_ANC_SQL = text("""
WITH RECURSIVE up(id, parent_id, depth) AS (
    SELECT id, parent_id, 0 FROM ontology_concepts WHERE id = :root
    UNION
    SELECT c.id, c.parent_id, up.depth + 1 FROM ontology_concepts c JOIN up ON c.id = up.parent_id
    WHERE up.depth < 24
)
SELECT id FROM up ORDER BY depth
""")


def descendants(concept_id: str, include_self: bool = True) -> List[str]:
    with _session() as db:
        if db is None:
            return [concept_id] if include_self else []
        try:
            ids = [r[0] for r in db.execute(_DESC_SQL, {"root": concept_id}).fetchall()]
        except Exception as exc:  # noqa: BLE001
            logger.debug("descendants failed: %s", exc)
            ids = [concept_id]
    return ids if include_self else [i for i in ids if i != concept_id]


def ancestors(concept_id: str, include_self: bool = True) -> List[str]:
    with _session() as db:
        if db is None:
            return [concept_id] if include_self else []
        try:
            ids = [r[0] for r in db.execute(_ANC_SQL, {"root": concept_id}).fetchall()]
        except Exception as exc:  # noqa: BLE001
            logger.debug("ancestors failed: %s", exc)
            ids = [concept_id]
    return ids if include_self else [i for i in ids if i != concept_id]


def expand(ids: Iterable[str]) -> List[str]:
    """Descendants plus ancestors of each id, never siblings."""
    out: List[str] = []
    for cid in ids or []:
        for x in descendants(cid) + ancestors(cid):
            if x not in out:
                out.append(x)
    return out


# --------------------------------------------------------------------------- annotations
def annotate(subject_type: str, subject_id: str, predicate: str, concept_id: str, source: str = "user") -> bool:
    with _session() as db:
        if db is None:
            return False
        try:
            hit = (db.query(Annotation).filter(Annotation.subject_type == str(subject_type),
                                               Annotation.subject_id == str(subject_id),
                                               Annotation.predicate == str(predicate),
                                               Annotation.concept_id == concept_id).first())
            if hit is not None:
                return False
            db.add(Annotation(subject_type=str(subject_type), subject_id=str(subject_id), predicate=str(predicate),
                              concept_id=concept_id, source=source))
            db.commit()
            return True
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.debug("annotate failed: %s", exc)
            return False


def set_annotations(subject_type: str, subject_id: str, predicate: str, concept_ids: Iterable[str],
                    source: str = "inferred") -> int:
    """Replace the whole predicate for the subject."""
    subject_type, predicate = str(getattr(subject_type, "value", subject_type)), str(getattr(predicate, "value",
                                                                                              predicate))
    with _session() as db:
        if db is None:
            return 0
        try:
            db.query(Annotation).filter(Annotation.subject_type == subject_type,
                                        Annotation.subject_id == str(subject_id),
                                        Annotation.predicate == predicate).delete(synchronize_session=False)
            n = 0
            for cid in dict.fromkeys(c for c in concept_ids or [] if c):
                db.add(Annotation(subject_type=subject_type, subject_id=str(subject_id), predicate=predicate,
                                  concept_id=cid, source=source))
                n += 1
            db.commit()
            return n
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning("set_annotations failed for %s %s: %s", subject_type, subject_id, exc)
            return 0


def annotations_for(subject_type: str, subject_id: str) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    with _session() as db:
        if db is None:
            return out
        try:
            rows = db.query(Annotation).filter(Annotation.subject_type == str(subject_type),
                                               Annotation.subject_id == str(subject_id)).all()
        except Exception:  # noqa: BLE001
            return out
    for r in rows:
        out.setdefault(r.predicate, []).append(r.concept_id)
    return out


def annotation_sources(subject_type: str, subject_id: str, predicate: Optional[str] = None) -> Dict[str, str]:
    with _session() as db:
        if db is None:
            return {}
        try:
            q = db.query(Annotation).filter(Annotation.subject_type == str(subject_type),
                                            Annotation.subject_id == str(subject_id))
            if predicate:
                q = q.filter(Annotation.predicate == str(predicate))
            return {r.concept_id: r.source for r in q.all()}
        except Exception:  # noqa: BLE001
            return {}


def annotations_for_many(subject_type: str, subject_ids: Iterable[str]) -> Dict[str, Dict[str, List[str]]]:
    ids = [str(i) for i in subject_ids or [] if i]
    out: Dict[str, Dict[str, List[str]]] = {i: {} for i in ids}
    if not ids:
        return out
    with _session() as db:
        if db is None:
            return out
        try:
            rows = db.query(Annotation).filter(Annotation.subject_type == str(subject_type),
                                               Annotation.subject_id.in_(ids)).all()
        except Exception:  # noqa: BLE001
            return out
    for r in rows:
        out.setdefault(r.subject_id, {}).setdefault(r.predicate, []).append(r.concept_id)
    return out


def subjects_with(subject_type: str, predicate: str, concept_ids: Iterable[str]) -> List[str]:
    ids = [c for c in concept_ids or [] if c]
    if not ids:
        return []
    with _session() as db:
        if db is None:
            return []
        try:
            rows = (db.query(Annotation.subject_id).filter(Annotation.subject_type == str(subject_type),
                                                           Annotation.predicate == str(predicate),
                                                           Annotation.concept_id.in_(ids)).distinct().all())
            return [r[0] for r in rows]
        except Exception:  # noqa: BLE001
            return []


def _bare_tier(concept_id: str) -> str:
    return concept_id.split(".", 1)[1] if concept_id.startswith("agent_tier.") else concept_id


def tier_for_agent(agent_id: str) -> Optional[str]:
    tiers = annotations_for(SubjectType.AGENT.value, agent_id).get(Predicate.HAS_TIER.value) or []
    return _bare_tier(tiers[0]) if tiers else None


def tiers_for_agents(agent_ids: Iterable[str]) -> Dict[str, str]:
    many = annotations_for_many(SubjectType.AGENT.value, agent_ids)
    return {aid: _bare_tier(p[Predicate.HAS_TIER.value][0]) for aid, p in many.items()
            if p.get(Predicate.HAS_TIER.value)}


# --------------------------------------------------------------------------- status
def is_seeded() -> bool:
    with _session() as db:
        if db is None:
            return False
        try:
            return db.query(Concept.id).filter(Concept.scheme_id == "domain").first() is not None
        except Exception:  # noqa: BLE001
            return False


def counts() -> Dict[str, int]:
    with _session() as db:
        if db is None:
            return {"schemes": 0, "concepts": 0, "annotations": 0, "links": 0}
        try:
            return {"schemes": db.query(ConceptScheme).count(), "concepts": db.query(Concept).count(),
                    "annotations": db.query(Annotation).count(), "links": db.query(ConceptLink).count()}
        except Exception:  # noqa: BLE001
            return {"schemes": 0, "concepts": 0, "annotations": 0, "links": 0}


__all__ = [
    "VocabularyError", "level_name", "list_schemes", "list_concepts", "get_concept", "descendants", "ancestors",
    "expand", "annotate", "set_annotations", "annotations_for", "annotation_sources", "annotations_for_many",
    "subjects_with", "tier_for_agent", "tiers_for_agents", "is_seeded", "counts",
]


# --------------------------------------------------------------------------- vocabulary CRUD
def _refuse_closed(scheme: str) -> None:
    if scheme in CLOSED_SCHEMES:
        raise VocabularyError(f"'{scheme}' is a closed vocabulary — it is defined in code (app/catalog/vocab.py).")


def _need_db(db: Any) -> None:
    if db is None:
        raise VocabularyError("The platform database is not available.")


def create_scheme(scheme_id: str, label: str, description: str = "") -> Dict[str, Any]:
    scheme_id = (scheme_id or "").strip()
    if not re.match(r"^[a-z][a-z0-9_]*$", scheme_id):
        raise VocabularyError("A scheme id is lowercase letters, digits and underscores, starting with a letter.")
    _refuse_closed(scheme_id)
    with _session() as db:
        _need_db(db)
        if db.get(ConceptScheme, scheme_id) is not None:
            raise VocabularyError(f"Scheme '{scheme_id}' already exists.")
        db.add(ConceptScheme(id=scheme_id, label=label or scheme_id, description=description or ""))
        db.commit()
    return {"id": scheme_id, "label": label or scheme_id, "description": description or ""}


def update_scheme(scheme_id: str, label: Optional[str] = None, description: Optional[str] = None) -> Dict[str, Any]:
    _refuse_closed(scheme_id)
    with _session() as db:
        _need_db(db)
        s = db.get(ConceptScheme, scheme_id)
        if s is None:
            raise VocabularyError(f"There is no scheme '{scheme_id}'.")
        if label is not None:
            s.label = label
        if description is not None:
            s.description = description
        db.commit()
        return {"id": s.id, "label": s.label, "description": s.description or ""}


def _purge_concepts(db: Any, ids: List[str]) -> Dict[str, int]:
    """Delete concepts with their annotations, links, process documents and templates."""
    if not ids:
        return {"concepts": 0}
    out = {"annotations": db.query(Annotation).filter(Annotation.concept_id.in_(ids)).delete(synchronize_session=False),
           "links": db.query(ConceptLink).filter((ConceptLink.source_concept_id.in_(ids))
                                                 | (ConceptLink.target_concept_id.in_(ids)))
           .delete(synchronize_session=False)}
    try:
        from app.process.models import ProcessDocument, ProcessTemplate

        out["documents"] = db.query(ProcessDocument).filter(ProcessDocument.concept_id.in_(ids)) \
            .delete(synchronize_session=False)
        out["templates"] = db.query(ProcessTemplate).filter(ProcessTemplate.concept_id.in_(ids)) \
            .delete(synchronize_session=False)
    except Exception as exc:  # noqa: BLE001
        logger.debug("process rows not purged: %s", exc)
    out["concepts"] = db.query(Concept).filter(Concept.id.in_(ids)).delete(synchronize_session=False)
    return out


def delete_scheme(scheme_id: str, cascade: bool = False) -> Dict[str, Any]:
    _refuse_closed(scheme_id)
    with _session() as db:
        _need_db(db)
        s = db.get(ConceptScheme, scheme_id)
        if s is None:
            raise VocabularyError(f"There is no scheme '{scheme_id}'.")
        ids = [r[0] for r in db.query(Concept.id).filter(Concept.scheme_id == scheme_id).all()]
        if ids and not cascade:
            raise VocabularyError(f"Scheme '{scheme_id}' still has {len(ids)} concept(s). Pass cascade=true to "
                                  f"remove them too.")
        removed = _purge_concepts(db, ids)
        db.delete(s)
        db.commit()
        return {"deleted": scheme_id, "removed": removed}


def create_concept(concept_id: str, scheme: str, label: str, parent: Optional[str] = None, definition: str = "",
                   synonyms: Optional[List[str]] = None) -> Dict[str, Any]:
    concept_id = (concept_id or "").strip()
    if not re.match(r"^[a-z0-9_]+(\.[a-z0-9_]+)*$", concept_id):
        raise VocabularyError("A concept id is dotted lowercase words, for example domain.lending.mortgage.")
    _refuse_closed(scheme)
    with _session() as db:
        _need_db(db)
        if db.get(ConceptScheme, scheme) is None:
            raise VocabularyError(f"There is no scheme '{scheme}'.")
        if db.get(Concept, concept_id) is not None:
            raise VocabularyError(f"Concept '{concept_id}' already exists.")
        if parent:
            p = db.get(Concept, parent)
            if p is None:
                raise VocabularyError(f"The parent '{parent}' does not exist.")
            if p.scheme_id != scheme:
                raise VocabularyError(f"The parent '{parent}' is in scheme '{p.scheme_id}', not '{scheme}'.")
        c = Concept(id=concept_id, scheme_id=scheme, parent_id=parent or None, label=label or concept_id,
                    definition=definition or "", synonyms=list(synonyms or []))
        db.add(c)
        db.commit()
    return get_concept(concept_id) or {"id": concept_id}


def update_concept(concept_id: str, label: Optional[str] = None, parent: Optional[str] = None,
                   definition: Optional[str] = None, synonyms: Optional[List[str]] = None,
                   clear_parent: bool = False) -> Dict[str, Any]:
    with _session() as db:
        _need_db(db)
        c = db.get(Concept, concept_id)
        if c is None:
            raise VocabularyError(f"There is no concept '{concept_id}'.")
        _refuse_closed(c.scheme_id)
        if parent:
            if parent == concept_id:
                raise VocabularyError("A concept cannot be its own parent.")
            p = db.get(Concept, parent)
            if p is None:
                raise VocabularyError(f"The parent '{parent}' does not exist.")
            if p.scheme_id != c.scheme_id:
                raise VocabularyError(f"The parent '{parent}' is in scheme '{p.scheme_id}', not '{c.scheme_id}'.")
            if parent in descendants(concept_id, include_self=False):
                raise VocabularyError(f"'{parent}' is below '{concept_id}' — that would make a cycle.")
            c.parent_id = parent
        elif clear_parent:
            c.parent_id = None
        if label is not None:
            c.label = label
        if definition is not None:
            c.definition = definition
        if synonyms is not None:
            c.synonyms = list(synonyms)
        db.commit()
    return get_concept(concept_id) or {"id": concept_id}


def _linked_processes(db: Any, ids: List[str]) -> List[str]:
    return [r[0] for r in db.query(ConceptLink.source_concept_id)
            .filter(ConceptLink.target_concept_id.in_(ids)).all()]


def concept_usage(concept_id: str) -> Dict[str, Any]:
    with _session() as db:
        if db is None:
            return {"children": 0, "annotations": 0, "subjects": [], "processes": [], "documents": 0}
        children = db.query(Concept).filter(Concept.parent_id == concept_id).count()
        anns = db.query(Annotation).filter(Annotation.concept_id == concept_id).all()
        processes = _linked_processes(db, [concept_id])
        docs = 0
        try:
            from app.process.models import ProcessDocument

            docs = db.query(ProcessDocument).filter(ProcessDocument.concept_id == concept_id).count()
        except Exception:  # noqa: BLE001
            pass
    return {"children": children, "annotations": len(anns),
            "subjects": [{"subject_type": a.subject_type, "subject_id": a.subject_id, "predicate": a.predicate}
                         for a in anns[:50]],
            "processes": processes, "documents": docs}


def delete_concept(concept_id: str, cascade: bool = False) -> Dict[str, Any]:
    with _session() as db:
        _need_db(db)
        c = db.get(Concept, concept_id)
        if c is None:
            raise VocabularyError(f"There is no concept '{concept_id}'.")
        _refuse_closed(c.scheme_id)
    usage = concept_usage(concept_id)
    if not cascade and (usage["children"] or usage["annotations"] or usage["processes"] or usage["documents"]):
        parts = []
        if usage["children"]:
            parts.append(f"{usage['children']} child concept(s)")
        if usage["annotations"]:
            parts.append(f"{usage['annotations']} tag(s)")
        if usage["processes"]:
            parts.append(f"{len(usage['processes'])} linked process(es)")
        if usage["documents"]:
            parts.append(f"{usage['documents']} process document(s)")
        raise VocabularyError(f"'{concept_id}' still has {', '.join(parts)}. Pass cascade=true to remove them too.")
    ids = descendants(concept_id)
    procs: List[str] = []
    for pid in usage["processes"]:
        procs += descendants(pid)
    with _session() as db:
        _need_db(db)
        removed = _purge_concepts(db, list(dict.fromkeys(ids + procs)))
        db.commit()
    return {"deleted": concept_id, "removed": removed}


# --------------------------------------------------------------------------- annotation CRUD
def add_annotation(subject_type: str, subject_id: str, predicate: str, concept_id: str,
                   source: str = "user") -> Dict[str, Any]:
    with _session() as db:
        _need_db(db)
        if db.get(Concept, concept_id) is None:
            raise VocabularyError(f"There is no concept '{concept_id}'.")
        hit = (db.query(Annotation).filter(Annotation.subject_type == subject_type,
                                           Annotation.subject_id == str(subject_id),
                                           Annotation.predicate == predicate,
                                           Annotation.concept_id == concept_id).first())
        if hit is None:
            db.add(Annotation(subject_type=subject_type, subject_id=str(subject_id), predicate=predicate,
                              concept_id=concept_id, source=source))
        elif hit.source != source and source in ("user", "seed"):
            hit.source = source  # re-asserting upgrades the provenance
        db.commit()
    return {"subject_type": subject_type, "subject_id": subject_id, "predicate": predicate,
            "concept_id": concept_id, "source": source}


def remove_annotation(subject_type: str, subject_id: str, predicate: str, concept_id: str) -> bool:
    with _session() as db:
        _need_db(db)
        n = (db.query(Annotation).filter(Annotation.subject_type == subject_type,
                                         Annotation.subject_id == str(subject_id),
                                         Annotation.predicate == predicate, Annotation.concept_id == concept_id)
             .delete(synchronize_session=False))
        db.commit()
        return bool(n)


def delete_subject_annotations(subject_type: str, subject_id: str) -> int:
    with _session() as db:
        if db is None:
            return 0
        try:
            n = (db.query(Annotation).filter(Annotation.subject_type == str(subject_type),
                                             Annotation.subject_id == str(subject_id))
                 .delete(synchronize_session=False))
            db.commit()
            return n
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning("Could not forget the tags of %s %s: %s", subject_type, subject_id, exc)
            return 0


def _ann_dict(a: Annotation) -> Dict[str, Any]:
    return {"id": a.id, "subject_type": a.subject_type, "subject_id": a.subject_id, "predicate": a.predicate,
            "concept_id": a.concept_id, "source": a.source}


def search_annotations(subject_type: Optional[str] = None, predicate: Optional[str] = None,
                       concept_id: Optional[str] = None, source: Optional[str] = None,
                       limit: int = 500) -> List[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return []
        q = db.query(Annotation)
        if subject_type:
            q = q.filter(Annotation.subject_type == subject_type)
        if predicate:
            q = q.filter(Annotation.predicate == predicate)
        if concept_id:
            q = q.filter(Annotation.concept_id == concept_id)
        if source:
            q = q.filter(Annotation.source == source)
        return [_ann_dict(a) for a in q.order_by(Annotation.id).limit(max(1, int(limit))).all()]


def all_annotations() -> List[Dict[str, Any]]:
    return search_annotations(limit=100000)


# --------------------------------------------------------------------------- cross-scheme links
def link_concepts(source: str, target: str, predicate: str = ConceptLinkPredicate.PART_OF_DOMAIN.value,
                  origin: str = "user") -> Dict[str, Any]:
    with _session() as db:
        _need_db(db)
        s, t = db.get(Concept, source), db.get(Concept, target)
        if s is None or t is None:
            raise VocabularyError(f"There is no concept '{source if s is None else target}'.")
        if s.scheme_id != "process" or t.scheme_id != "domain":
            raise VocabularyError("A process is linked to a domain: the source must be a process concept and the "
                                  "target a domain concept.")
        hit = (db.query(ConceptLink).filter(ConceptLink.source_concept_id == source, ConceptLink.predicate == predicate,
                                            ConceptLink.target_concept_id == target).first())
        if hit is None:
            db.add(ConceptLink(source_concept_id=source, predicate=predicate, target_concept_id=target, source=origin))
            db.commit()
    return {"source": source, "predicate": predicate, "target": target}


def unlink_concepts(source: str, target: str, predicate: str = ConceptLinkPredicate.PART_OF_DOMAIN.value) -> bool:
    with _session() as db:
        _need_db(db)
        n = (db.query(ConceptLink).filter(ConceptLink.source_concept_id == source, ConceptLink.predicate == predicate,
                                          ConceptLink.target_concept_id == target).delete(synchronize_session=False))
        db.commit()
        return bool(n)


def all_links() -> List[Dict[str, Any]]:
    with _session() as db:
        if db is None:
            return []
        try:
            return [{"source": l.source_concept_id, "predicate": l.predicate, "target": l.target_concept_id,
                     "origin": l.source} for l in db.query(ConceptLink).all()]
        except Exception:  # noqa: BLE001
            return []


def _ancestor_chain(concept_id: str) -> List[str]:
    """Ancestors, nearest first (excluding the concept itself)."""
    return ancestors(concept_id, include_self=False)


def domain_of(process_id: str) -> Optional[str]:
    chain = [process_id] + _ancestor_chain(process_id)
    links = {l["source"]: l["target"] for l in all_links()
             if l["predicate"] == ConceptLinkPredicate.PART_OF_DOMAIN.value}
    for cid in chain:
        if cid in links:
            return links[cid]
    return None


def processes_under(domain_ids: Iterable[str], include_ancestors: bool = True) -> List[str]:
    domains: Set[str] = set()
    for d in domain_ids or []:
        domains.update(descendants(d))
        if include_ancestors:
            domains.update(ancestors(d))
    roots = [l["source"] for l in all_links()
             if l["predicate"] == ConceptLinkPredicate.PART_OF_DOMAIN.value and l["target"] in domains]
    out: List[str] = []
    for r in roots:
        for p in descendants(r):
            if p not in out:
                out.append(p)
    return out


# --------------------------------------------------------------------------- one tree
def tree_parent(concept_id: str) -> Optional[str]:
    c = get_concept(concept_id)
    if c is None:
        return None
    if c["parent_id"]:
        return c["parent_id"]
    if c["scheme_id"] == "process":
        for l in all_links():
            if l["source"] == concept_id and l["predicate"] == ConceptLinkPredicate.PART_OF_DOMAIN.value:
                return l["target"]
    return None


def tree_path(concept_id: str) -> List[str]:
    """Root first."""
    path: List[str] = []
    cur: Optional[str] = concept_id
    guard = 0
    while cur and guard < 24 and cur not in path:
        path.append(cur)
        cur = tree_parent(cur)
        guard += 1
    return list(reversed(path))


def tree_children(concept_id: str) -> List[str]:
    with _session() as db:
        if db is None:
            return []
        kids = [r[0] for r in db.query(Concept.id).filter(Concept.parent_id == concept_id).all()]
    c = get_concept(concept_id)
    if c and c["scheme_id"] == "domain":
        kids += [l["source"] for l in all_links()
                 if l["target"] == concept_id and l["predicate"] == ConceptLinkPredicate.PART_OF_DOMAIN.value]
    return kids


def tree_descendants(concept_id: str, include_self: bool = True) -> List[str]:
    out: List[str] = [concept_id] if include_self else []
    stack = [concept_id]
    seen = {concept_id}
    while stack:
        cur = stack.pop()
        for k in tree_children(cur):
            if k not in seen:
                seen.add(k)
                out.append(k)
                stack.append(k)
    return out


def tree_ancestors(concept_id: str, include_self: bool = False) -> List[str]:
    path = tree_path(concept_id)
    out = list(reversed(path))
    return out if include_self else out[1:]


def _slug(text_: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text_ or "").lower()).strip("_") or "process"


def ensure_tree_path(domain_id: str, names: List[str], source: str = "import") -> Optional[str]:
    """Find or create the process path ``names`` under a domain; returns the deepest id."""
    if not names:
        return domain_id
    with _session() as db:
        _need_db(db)
        if db.get(Concept, domain_id) is None:
            raise VocabularyError(f"There is no concept '{domain_id}'.")
        if db.get(ConceptScheme, "process") is None:
            db.add(ConceptScheme(id="process", label="Process", description="Business processes."))
            db.flush()
        parent: Optional[str] = None
        for depth, name in enumerate(n for n in names if n and n.strip()):
            name = name.strip()
            if parent is None:
                root_ids = [l.source_concept_id for l in db.query(ConceptLink)
                            .filter(ConceptLink.target_concept_id == domain_id,
                                    ConceptLink.predicate == ConceptLinkPredicate.PART_OF_DOMAIN.value).all()]
                candidates = db.query(Concept).filter(Concept.id.in_(root_ids)).all() if root_ids else []
            else:
                candidates = db.query(Concept).filter(Concept.parent_id == parent).all()
            hit = next((c for c in candidates if c.label.strip().lower() == name.lower()), None)
            if hit is not None:
                parent = hit.id
                continue
            base = (f"process.{_slug(domain_id.split('.', 1)[-1])}.{_slug(name)}" if parent is None
                    else f"{parent}.{_slug(name)}")
            new_id, n = base, 2
            while db.get(Concept, new_id) is not None:
                new_id = f"{base}_{n}"
                n += 1
            db.add(Concept(id=new_id, scheme_id="process", parent_id=parent, label=name, definition="", synonyms=[]))
            db.flush()
            if parent is None:
                db.add(ConceptLink(source_concept_id=new_id, predicate=ConceptLinkPredicate.PART_OF_DOMAIN.value,
                                   target_concept_id=domain_id, source=source))
            parent = new_id
        db.commit()
        return parent
