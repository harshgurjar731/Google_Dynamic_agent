"""The ontology and catalog API: the vocabulary (schemes and concepts — the industry →
domain → subdomain tree and the process tree), typed annotations that link resources to
concepts, the connected knowledge graph, goal scoping, LLM classification. Writes from
here carry ``source="user"``, which is what promotes a capability gap from advisory to
publish-blocking. Industry knowledge lives in ``routes/industry_knowledge.py``."""
import asyncio
import logging
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.catalog import store
from app.catalog.store import VocabularyError
from app.catalog.vocab import ConceptLinkPredicate, Predicate, SubjectType, tier_labels
from app.config import settings
from app.dependencies import get_ai_client
from app.services import delete_rules

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ontology", tags=["ontology"])


class SchemeBody(BaseModel):
    id: str
    label: str
    description: str = ""


class SchemePatch(BaseModel):
    label: Optional[str] = None
    description: Optional[str] = None


class ConceptBody(BaseModel):
    id: str
    scheme_id: str
    label: str
    parent_id: Optional[str] = None
    definition: str = ""
    synonyms: List[str] = Field(default_factory=list)


class ConceptPatch(BaseModel):
    label: Optional[str] = None
    parent_id: Optional[str] = None
    definition: Optional[str] = None
    synonyms: Optional[List[str]] = None
    clear_parent: bool = False


class BulkBody(BaseModel):
    subject_type: str
    subject_ids: List[str] = Field(default_factory=list)


class SetAnnotationsBody(BaseModel):
    subject_type: str
    subject_id: str
    predicate: str
    concept_ids: List[str] = Field(default_factory=list)
    source: str = "user"


class OneAnnotationBody(BaseModel):
    subject_type: str
    subject_id: str
    predicate: str
    concept_id: str
    source: str = "user"


class ClassifyBody(BaseModel):
    name: str
    description: str = ""
    instructions: str = ""
    subject_kind: str = "agent"
    subject_type: Optional[str] = None
    subject_id: Optional[str] = None


def _vocab_guard(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except VocabularyError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


async def _off(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    return await asyncio.to_thread(_vocab_guard, fn, *args, **kwargs)


# --------------------------------------------------------------------------- read
@router.get("")
async def overview() -> Dict[str, Any]:
    return {"seeded": await asyncio.to_thread(store.is_seeded), "counts": await asyncio.to_thread(store.counts),
            "schemes": await asyncio.to_thread(store.list_schemes),
            "predicates": [p.value for p in Predicate] + [p.value for p in ConceptLinkPredicate],
            "subject_types": [s.value for s in SubjectType],
            "level_names": {"domain": list(store.DOMAIN_LEVEL_NAMES), "process": list(store.PROCESS_LEVEL_NAMES)}}


@router.get("/tiers")
async def tiers() -> Dict[str, Any]:
    return {"tiers": tier_labels()}


@router.get("/schemes")
async def schemes() -> Dict[str, Any]:
    return {"schemes": await asyncio.to_thread(store.list_schemes)}


@router.get("/concepts")
async def concepts(scheme: Optional[str] = None) -> Dict[str, Any]:
    rows = await asyncio.to_thread(store.list_concepts, scheme)
    return {"concepts": rows, "count": len(rows)}


@router.get("/concepts/{concept_id}/descendants")
async def descendants(concept_id: str) -> Dict[str, Any]:
    return {"concept_id": concept_id, "descendants": await asyncio.to_thread(store.descendants, concept_id)}


@router.get("/concepts/{concept_id}/usage")
async def concept_usage(concept_id: str) -> Dict[str, Any]:
    if await asyncio.to_thread(store.get_concept, concept_id) is None:
        raise HTTPException(status_code=404, detail="Concept not found.")
    return {"concept_id": concept_id, **await asyncio.to_thread(store.concept_usage, concept_id)}


# --------------------------------------------------------------------------- vocabulary writes
@router.post("/schemes", status_code=201)
async def create_scheme(body: SchemeBody) -> Dict[str, Any]:
    return await _off(store.create_scheme, body.id, body.label, body.description)


@router.patch("/schemes/{scheme_id}")
async def update_scheme(scheme_id: str, body: SchemePatch) -> Dict[str, Any]:
    return await _off(store.update_scheme, scheme_id, body.label, body.description)


@router.delete("/schemes/{scheme_id}")
async def delete_scheme(scheme_id: str, cascade: bool = False) -> Dict[str, Any]:
    ids = [c["id"] for c in await asyncio.to_thread(store.list_concepts, scheme_id)]
    result = await _off(store.delete_scheme, scheme_id, cascade)
    result["neo4j"] = await asyncio.to_thread(delete_rules.forget_concepts_in_neo4j, ids)
    return result


@router.post("/concepts", status_code=201)
async def create_concept(body: ConceptBody) -> Dict[str, Any]:
    return await _off(store.create_concept, body.id, body.scheme_id, body.label, body.parent_id or None,
                      body.definition, body.synonyms)


@router.patch("/concepts/{concept_id}")
async def update_concept(concept_id: str, body: ConceptPatch) -> Dict[str, Any]:
    return await _off(store.update_concept, concept_id, label=body.label, parent=body.parent_id or None,
                      definition=body.definition, synonyms=body.synonyms, clear_parent=body.clear_parent)


@router.delete("/concepts/{concept_id}")
async def delete_concept(concept_id: str, cascade: bool = False) -> Dict[str, Any]:
    ids = await asyncio.to_thread(store.descendants, concept_id) if cascade else [concept_id]
    result = await _off(store.delete_concept, concept_id, cascade)
    result["neo4j"] = await asyncio.to_thread(delete_rules.forget_concepts_in_neo4j, ids)
    return result


# --------------------------------------------------------------------------- annotations
@router.get("/annotations")
async def search_annotations(subject_type: Optional[str] = None, predicate: Optional[str] = None,
                             concept_id: Optional[str] = None, source: Optional[str] = None,
                             limit: int = Query(500, ge=1, le=5000)) -> Dict[str, Any]:
    rows = await asyncio.to_thread(store.search_annotations, subject_type, predicate, concept_id, source, limit)
    return {"annotations": rows, "count": len(rows)}


@router.post("/annotations/bulk")
async def bulk_annotations(body: BulkBody) -> Dict[str, Any]:
    found = await asyncio.to_thread(store.annotations_for_many, body.subject_type, body.subject_ids)
    return {"subject_type": body.subject_type,
            "annotations": {sid: found.get(sid) or {} for sid in body.subject_ids}}


@router.put("/annotations")
async def set_annotations(body: SetAnnotationsBody) -> Dict[str, Any]:
    written = await _off(store.set_annotations, body.subject_type, body.subject_id, body.predicate,
                         body.concept_ids, body.source or "user")
    return {"subject_type": body.subject_type, "subject_id": body.subject_id, "predicate": body.predicate,
            "concept_ids": written if isinstance(written, list) else body.concept_ids}


@router.post("/annotations/one", status_code=201)
async def add_annotation(body: OneAnnotationBody) -> Dict[str, Any]:
    return await _off(store.add_annotation, body.subject_type, body.subject_id, body.predicate, body.concept_id,
                      body.source or "user")


@router.delete("/annotations/one")
async def remove_annotation(subject_type: str, subject_id: str, predicate: str, concept_id: str) -> Dict[str, Any]:
    removed = await _off(store.remove_annotation, subject_type, subject_id, predicate, concept_id)
    return {"removed": bool(removed)}


@router.get("/annotations/{subject_type}/{subject_id}")
async def subject_annotations(subject_type: str, subject_id: str) -> Dict[str, Any]:
    return {"subject_type": subject_type, "subject_id": subject_id,
            "annotations": await asyncio.to_thread(store.annotations_for, subject_type, subject_id),
            "sources": await asyncio.to_thread(store.annotation_sources, subject_type, subject_id)}


@router.delete("/annotations/{subject_type}/{subject_id}")
async def forget_subject(subject_type: str, subject_id: str) -> Dict[str, Any]:
    return {"removed": await asyncio.to_thread(store.delete_subject_annotations, subject_type, subject_id)}


# --------------------------------------------------------------------------- graph and scope
@router.get("/graph")
async def graph(kinds: Optional[str] = None, scheme: Optional[str] = None, root_concept: Optional[str] = None,
                subject_type: Optional[str] = None, search: Optional[str] = None, include_orphans: bool = True,
                hops: int = Query(1, ge=1, le=3), include_processes: Optional[bool] = None,
                client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.ontology.graph import build_graph

    kind_list = [k.strip() for k in (kinds or "").split(",") if k.strip()]
    return await build_graph(client, kinds=kind_list or None, scheme=scheme, root_concept=root_concept,
                             subject_type=subject_type, search=search, include_orphans=include_orphans,
                             hops=hops, include_processes=include_processes)


def _scope(goal: str) -> Dict[str, Any]:
    from app.catalog import match

    scope = match.scope_for_goal(goal)
    scores = [{"id": c["id"], "label": c.get("label"), "score": c["score"]}
              for c in match.score_concepts(goal, "domain")[:8]]
    processes: List[Dict[str, Any]] = []
    try:
        from app.process.resolver import candidates_for

        processes = candidates_for(goal, scope)
    except Exception as exc:  # noqa: BLE001 - advisory only
        logger.debug("process candidates for scope failed: %s", exc)
    return {"goal": goal, "scoped": bool(scope.get("scoped")), "domains": scope.get("domains") or [],
            "label": match.describe_scope(scope), "concepts": scope.get("concepts") or [], "scores": scores,
            "processes": processes, "process_threshold": settings.PROCESS_MATCH_MIN_SCORE}


@router.get("/scope")
async def scope(goal: str = "") -> Dict[str, Any]:
    return await asyncio.to_thread(_scope, goal)


@router.get("/scope/graph")
async def scope_graph(goal: str = "", client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.ontology.graph import build_graph

    info = await asyncio.to_thread(_scope, goal)
    if not info["scoped"] or not info["domains"]:
        return {"goal": goal, "scoped": False, "nodes": [], "edges": [], "counts": {}}
    nodes: Dict[str, Dict[str, Any]] = {}
    edges: Dict[Any, Dict[str, Any]] = {}
    for d in info["domains"]:
        g = await build_graph(client, root_concept=d["id"], include_orphans=False)
        for n in g.get("nodes") or []:
            nodes.setdefault(n["id"], n)
        for e in g.get("edges") or []:
            edges.setdefault((e.get("source"), e.get("target"), e.get("predicate") or e.get("kind")), e)
    counts: Dict[str, int] = {}
    for n in nodes.values():
        counts[n.get("kind") or "?"] = counts.get(n.get("kind") or "?", 0) + 1
    return {"goal": goal, "scoped": True, "domains": info["domains"], "nodes": list(nodes.values()),
            "edges": list(edges.values()), "counts": counts}


# --------------------------------------------------------------------------- classification
@router.post("/classify")
async def classify(body: ClassifyBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.catalog import tagging

    result = await tagging.classify(client, body.name, body.description, body.instructions, body.subject_kind)
    if not result:
        return {"classified": False, "detail": "The classifier returned nothing usable."}
    written: Dict[str, List[str]] = {}
    if body.subject_type and body.subject_id:
        written = await asyncio.to_thread(tagging.apply_classification, body.subject_type, body.subject_id, result,
                                          "user", body.subject_type == SubjectType.AGENT.value)
    return {"classified": True, "result": result, "written": written}
