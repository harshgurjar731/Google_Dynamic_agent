"""The Graph RAG API: upload a document to a RAG library, have an LLM extract a knowledge
graph from it (entities and relations, under the library's ontology), review and edit
the draft, and commit it to Neo4j. Also per-library rules, domains and ontologies,
unified and Cypher graph views, a retrieval workbench, the query optimiser agent and
the ingest/query timeline with a live stream.

The feature is additive: a library that is never graphed behaves as before and its
documents stay searchable with ``document_library``. Listing adopts library documents
that have no local row yet, since libraries predate this feature. Deleting a document
finishes even if the library call fails, so the three stores do not disagree."""
import asyncio
import json
import logging
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.dependencies import get_ai_client
from app.rag import entities as entity_tools
from app.rag import graph_store, ingest, library_domain, library_ontology, ontology_agent, optimizer, prompts
from app.rag import store, timeline, unified_graph
from app.services import library_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/rag", tags=["rag"])

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}
_STREAM_TICK_S = 2.0
_STREAM_MAX_TICKS = 600


# --------------------------------------------------------------------------- bodies
class RulesBody(BaseModel):
    rules: Optional[str] = None


class DomainsBody(BaseModel):
    domains: List[str] = Field(default_factory=list)


class OntologyBody(BaseModel):
    entity_types: Any = None
    predicates: Any = None
    prompt: Optional[str] = None
    summary: Optional[str] = None


class DraftBody(BaseModel):
    entities: List[Dict[str, Any]] = Field(default_factory=list)
    relations: List[Dict[str, Any]] = Field(default_factory=list)


class CypherBody(BaseModel):
    query: str = ""
    params: Dict[str, Any] = Field(default_factory=dict)
    limit: int = Field(default=200, ge=1, le=2000)


class SearchBody(BaseModel):
    query: str
    library_ids: List[str] = Field(default_factory=list)
    domains: List[str] = Field(default_factory=list)
    hops: int = Field(default=2, ge=1, le=3)
    limit: int = Field(default=12, ge=1, le=30)
    optimize: bool = True


class PreviewBody(BaseModel):
    query: str


# --------------------------------------------------------------------------- helpers
async def _library_name(lid: str) -> str:
    try:
        for lib in await library_service.list_libraries():
            if str(lib.get("id")) == str(lid):
                return lib.get("name") or lid
    except Exception as exc:  # noqa: BLE001
        logger.debug("library lookup failed: %s", exc)
    return lid


def _doc_or_404(doc_id: int) -> Dict[str, Any]:
    doc = store.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


def _schema(library_id: Optional[str]) -> Optional[entity_tools.Schema]:
    return entity_tools.Schema.for_library(library_id)


# --------------------------------------------------------------------------- status
@router.get("/status")
async def status() -> Dict[str, Any]:
    stats = await asyncio.to_thread(graph_store.stats)
    return {"graph": await asyncio.to_thread(graph_store.status), **stats}


@router.get("/overview")
async def overview() -> Dict[str, Any]:
    try:
        libraries = await library_service.list_libraries()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Could not list the document libraries: {exc}")
    ids = [str(lib.get("id")) for lib in libraries]
    counts = await asyncio.to_thread(store.counts_by_library)
    stats = await asyncio.to_thread(graph_store.stats, ids or None)
    domains = await asyncio.to_thread(library_domain.domains_for_many, ids)
    per_lib = stats.get("libraries") or {}
    cards = []
    for lib in libraries:
        lid = str(lib.get("id"))
        c = counts.get(lid) or {}
        graphed = c.get("graphed", 0)
        failed = sum(v for k, v in c.items() if k in ("failed", "error"))
        tracked = sum(c.values())
        approved = await asyncio.to_thread(library_ontology.get_approved, lid)
        docs = await asyncio.to_thread(store.list_documents, lid)
        g = per_lib.get(lid) or {}
        cards.append({"id": lid, "name": lib.get("name"), "description": lib.get("description"),
                      "document_count": lib.get("document_count"), "tracked": tracked, "graphed": graphed,
                      "pending": max(0, tracked - graphed - failed), "failed": failed,
                      "entities": g.get("entities", 0), "relations": g.get("relations", 0),
                      "has_rules": bool(await asyncio.to_thread(store.get_rules, lid)),
                      "serves_domain": domains.get(lid) or [],
                      "ontology_version": (approved or {}).get("version"),
                      "content_types": sorted({d.get("mime_type") for d in docs if d.get("mime_type")})})
    return {"libraries": cards, "graph": await asyncio.to_thread(graph_store.status),
            "totals": {"entities": stats.get("entities", 0), "relations": stats.get("relations", 0),
                       "documents": stats.get("documents", 0)},
            "entity_types": list(prompts.ENTITY_TYPES)}


# --------------------------------------------------------------------------- documents
@router.get("/libraries/{lid}/documents")
async def library_documents(lid: str) -> Dict[str, Any]:
    try:
        remote = await library_service.list_documents(lid)
    except Exception as exc:  # noqa: BLE001
        logger.info("listing library %s documents failed: %s", lid, exc)
        remote = []
    by_remote = {str(d.get("id")): d for d in remote}
    local = await asyncio.to_thread(store.list_documents, lid)
    known = {str(d.get("provider_doc_id")) for d in local}
    rules = await asyncio.to_thread(store.get_rules, lid)
    for rid, d in by_remote.items():
        if rid not in known:  # adopt documents uploaded before Graph RAG existed
            await asyncio.to_thread(store.upsert_document, lid, rid, d.get("filename") or "", d.get("mime_type"),
                                    rules or None)
    if len(known) < len(by_remote):
        local = await asyncio.to_thread(store.list_documents, lid)
    rows = []
    for d in local:
        r = by_remote.get(str(d.get("provider_doc_id")))
        rows.append({**d, "size": (r or {}).get("size"), "in_library": r is not None})
    rows.sort(key=lambda d: d.get("created_at") or "", reverse=True)
    return {"documents": rows, "rules": rules}


@router.post("/libraries/{lid}/documents", status_code=201)
async def upload_document(lid: str, file: UploadFile = File(...), rules: Optional[str] = Form(default=None),
                          auto_extract: bool = Form(default=True),
                          client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    content = await file.read()
    try:
        uploaded = await library_service.upload_document(lid, file.filename or "document", content,
                                                         file.content_type)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Upload failed: {exc}")
    effective = rules if rules is not None else (await asyncio.to_thread(store.get_rules, lid)) or None
    doc = await asyncio.to_thread(store.upsert_document, lid, str(uploaded.get("id")),
                                  uploaded.get("filename") or file.filename or "", file.content_type, effective)
    if auto_extract:
        trace_id = ingest.schedule(client, doc["id"], effective)
        doc = await asyncio.to_thread(store.update_document, doc["id"], status="indexing",
                                      trace_id=trace_id) or doc
    return doc


@router.post("/documents/{doc_id}/extract")
async def extract(doc_id: int, body: Optional[RulesBody] = None, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    doc = await asyncio.to_thread(_doc_or_404, doc_id)
    rules = body.rules if body and body.rules is not None else doc.get("rules")
    trace_id = ingest.schedule(client, doc_id, rules)
    return {"document_id": doc_id, "status": "scheduled", "trace_id": trace_id}


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: int, drop_from_library: bool = True) -> Dict[str, Any]:
    doc = await asyncio.to_thread(_doc_or_404, doc_id)
    graph = await asyncio.to_thread(graph_store.delete_document_graph, doc_id, doc.get("library_id"))
    if drop_from_library:
        try:
            await library_service.delete_document(doc["library_id"], doc["provider_doc_id"])
        except Exception as exc:  # noqa: BLE001 - finish the delete regardless
            logger.warning("deleting %s from library %s failed: %s", doc["provider_doc_id"], doc["library_id"], exc)
    await asyncio.to_thread(store.delete_document, doc_id)
    return {"deleted": doc_id, "graph": graph}


# --------------------------------------------------------------------------- rules and domains
@router.get("/libraries/{lid}/rules")
async def get_rules(lid: str) -> Dict[str, Any]:
    return {"rules": await asyncio.to_thread(store.get_rules, lid),
            "default_instructions": prompts.DEFAULT_EXTRACTION_INSTRUCTIONS,
            "entity_types": list(prompts.ENTITY_TYPES)}


@router.put("/libraries/{lid}/rules")
async def set_rules(lid: str, body: RulesBody) -> Dict[str, Any]:
    return {"rules": await asyncio.to_thread(store.set_rules, lid, body.rules)}


@router.get("/libraries/{lid}/domains")
async def get_domains(lid: str) -> Dict[str, Any]:
    from app.catalog import store as catalog_store

    return {"domains": await asyncio.to_thread(library_domain.domains_for, lid),
            "available": await asyncio.to_thread(catalog_store.list_concepts, "domain")}


async def _link(lid: str, domains: List[str]) -> List[str]:
    await asyncio.to_thread(unified_graph.link_library, lid, domains)
    return domains


@router.put("/libraries/{lid}/domains")
async def set_domains(lid: str, body: DomainsBody) -> Dict[str, Any]:
    saved = await asyncio.to_thread(library_domain.set_domains, lid, body.domains, "user")
    return {"domains": await _link(lid, saved)}


@router.post("/libraries/{lid}/domains/classify")
async def classify_domains(lid: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    domains = await library_domain.classify(client, lid, await _library_name(lid))
    return {"domains": await _link(lid, domains)}


# --------------------------------------------------------------------------- library ontology
@router.get("/libraries/{lid}/ontology")
async def get_ontology(lid: str) -> Dict[str, Any]:
    approved = await asyncio.to_thread(library_ontology.get_approved, lid)
    rules = await asyncio.to_thread(store.get_rules, lid)
    return {"approved": approved, "draft": await asyncio.to_thread(library_ontology.get_draft, lid),
            "history": await asyncio.to_thread(library_ontology.history, lid),
            "stale_documents": await asyncio.to_thread(library_ontology.stale_documents, lid),
            "architect": ontology_agent.status(), "fallback_types": list(prompts.ENTITY_TYPES),
            "effective_prompt": prompts.build_system_prompt(rules or None, approved)}


@router.post("/libraries/{lid}/ontology/propose")
async def propose_ontology(lid: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    try:
        return await ontology_agent.propose(client, lid, await _library_name(lid))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("ontology proposal failed")
        raise HTTPException(status_code=500, detail=f"The ontology proposal failed: {exc}")


@router.put("/libraries/{lid}/ontology")
async def save_ontology(lid: str, body: OntologyBody) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(library_ontology.save_draft, lid, body.entity_types, body.predicates,
                                       body.prompt, body.summary)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/libraries/{lid}/ontology/approve")
async def approve_ontology(lid: str) -> Dict[str, Any]:
    try:
        approved = await asyncio.to_thread(library_ontology.approve, lid)
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"approved": approved, "stale_documents": await asyncio.to_thread(library_ontology.stale_documents, lid)}


@router.delete("/libraries/{lid}/ontology/draft")
async def discard_ontology_draft(lid: str) -> Dict[str, Any]:
    return {"discarded": await asyncio.to_thread(library_ontology.discard_draft, lid)}


# --------------------------------------------------------------------------- drafts
@router.get("/documents/{doc_id}/draft")
async def get_draft(doc_id: int) -> Dict[str, Any]:
    doc = await asyncio.to_thread(_doc_or_404, doc_id)
    lid = doc.get("library_id")
    approved = await asyncio.to_thread(library_ontology.get_approved, lid)
    schema = _schema(lid)
    return {"document": doc, "draft": await asyncio.to_thread(store.get_draft, doc_id), "ontology": approved,
            "entity_types": schema.types if schema else list(prompts.ENTITY_TYPES),
            "predicates": schema.predicates if schema else []}


def _unmapped(body: DraftBody, schema: Optional[entity_tools.Schema]) -> Tuple[List[str], List[str]]:
    if schema is None:
        return [], []
    types = {t.lower() for t in schema.types}
    preds = {p.lower() for p in schema.predicates}
    ents = sorted({str(e.get("type") or "") for e in body.entities
                   if e.get("type") and str(e["type"]).lower() not in types})
    rels = sorted({str(r.get("predicate") or "") for r in body.relations
                   if preds and r.get("predicate") and str(r["predicate"]).lower() not in preds})
    return ents, rels


@router.put("/documents/{doc_id}/draft")
async def save_draft(doc_id: int, body: DraftBody) -> Dict[str, Any]:
    doc = await asyncio.to_thread(_doc_or_404, doc_id)
    schema = _schema(doc.get("library_id"))
    clean = entity_tools.sanitize_draft(body.model_dump(), schema)
    unmapped_entities, unmapped_predicates = _unmapped(body, schema)
    saved = await asyncio.to_thread(store.save_draft, doc_id, clean, None, doc.get("rules"), "edited")
    return {"draft": saved, "dropped_relations": max(0, len(body.relations) - len(clean.get("relations") or [])),
            "unmapped_entities": unmapped_entities, "unmapped_predicates": unmapped_predicates}


@router.post("/documents/{doc_id}/commit")
async def commit(doc_id: int) -> Dict[str, Any]:
    doc = await asyncio.to_thread(_doc_or_404, doc_id)
    try:
        return await ingest.commit(doc_id, await _library_name(doc["library_id"]))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("commit of document %s failed", doc_id)
        raise HTTPException(status_code=500, detail=f"The commit failed: {exc}")


# --------------------------------------------------------------------------- graph
@router.get("/graph/unified")
async def unified(library_id: Optional[str] = None, document_id: Optional[int] = None,
                  entity_limit: int = Query(unified_graph.NO_LIMIT, ge=1), include_documents: bool = True) -> Dict[str, Any]:
    return await asyncio.to_thread(unified_graph.snapshot, library_id, document_id, entity_limit, include_documents)


@router.post("/graph/sync-taxonomy")
async def sync_taxonomy() -> Dict[str, Any]:
    return await asyncio.to_thread(unified_graph.sync_taxonomy)


@router.post("/graph/query")
async def cypher(body: CypherBody) -> Dict[str, Any]:
    if not body.query.strip():
        raise HTTPException(status_code=400, detail="Enter a Cypher query.")
    if not await asyncio.to_thread(graph_store.available):
        raise HTTPException(status_code=503, detail="The knowledge graph (Neo4j) is not available.")
    try:
        return await asyncio.to_thread(graph_store.run_cypher, body.query, body.params, body.limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/graph")
async def graph(library_id: Optional[str] = None, document_id: Optional[int] = None,
                limit: int = Query(400, ge=10, le=2000)) -> Dict[str, Any]:
    snap = await asyncio.to_thread(graph_store.snapshot, library_id, document_id, limit)
    scope = "document" if document_id is not None else "library" if library_id else "all"
    return {**snap, "scope": scope}


# --------------------------------------------------------------------------- retrieval
@router.post("/search")
async def search(body: SearchBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.rag import domain_search

    result = await domain_search.search(client, body.query, body.library_ids or None, None, body.hops, body.limit,
                                        body.optimize)
    return {**result, "rendered": domain_search.render(result)}


@router.post("/agents/sync")
async def sync_agents(client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.rag import rag_tools

    return await rag_tools.backfill_rag_tool(client)


@router.get("/optimizer")
async def optimizer_status() -> Dict[str, Any]:
    return optimizer.status()


@router.post("/optimizer/ensure")
async def optimizer_ensure(reset: bool = False, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    try:
        agent = await optimizer.ensure_system_agent(client, reset=reset)
    except Exception as exc:  # noqa: BLE001
        logger.warning("optimizer ensure failed: %s", exc)
        agent = None
    if not agent:
        raise HTTPException(status_code=502, detail="Could not create the query optimiser agent — check the "
                                                    "workspace's Google credentials.")
    return {**optimizer.status(), "agent": agent}


@router.post("/optimizer/preview")
async def optimizer_preview(body: PreviewBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    return await optimizer.optimize(client, body.query)


# --------------------------------------------------------------------------- timeline
@router.get("/timeline")
async def timeline_list(subject: Optional[str] = None, scope: Optional[str] = None,
                        limit: int = Query(25, ge=1, le=100)) -> Dict[str, Any]:
    return {"traces": await asyncio.to_thread(timeline.traces, subject, scope, limit)}


@router.get("/timeline/{trace_id}")
async def timeline_trace(trace_id: str) -> Dict[str, Any]:
    events = await asyncio.to_thread(timeline.events_for, trace_id)
    if not events:
        raise HTTPException(status_code=404, detail="Timeline not found.")
    return {"trace_id": trace_id, "events": events}


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.get("/timeline/{trace_id}/stream")
async def timeline_stream(trace_id: str) -> StreamingResponse:
    async def _generate() -> AsyncIterator[str]:
        seen: Dict[Any, Tuple[Any, Any]] = {}
        idle = 0
        for tick in range(_STREAM_MAX_TICKS):
            events = await asyncio.to_thread(timeline.events_for, trace_id)
            if tick == 0 and not events:
                yield _sse("error", {"message": "Timeline not found."})
                yield _sse("done", {"trace_id": trace_id})
                return
            changed = False
            for ev in events:
                key = (ev.get("status"), ev.get("duration_ms"))
                if seen.get(ev.get("id")) != key:  # written on open and again on close
                    seen[ev.get("id")] = key
                    changed = True
                    yield _sse("stage", ev)
            running = any(e.get("status") in ("running", "started", "pending") for e in events)
            if changed:
                idle = 0
            else:
                idle += 1
                yield _sse("ping", {"tick": tick})
            if idle >= 2 and not running:
                yield _sse("done", {"trace_id": trace_id})
                return
            await asyncio.sleep(_STREAM_TICK_S)
        yield _sse("done", {"trace_id": trace_id, "timeout": True})

    return StreamingResponse(_generate(), media_type="text/event-stream", headers=_SSE_HEADERS)
