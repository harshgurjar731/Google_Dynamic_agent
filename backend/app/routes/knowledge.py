"""The Knowledge page API: build guidance, its sources (file, URL or text, extracted then
distilled into items by an LLM), a retrieval preview that returns exactly what a build
would receive, feedback statistics and embedding. Industry knowledge has its own API
(``routes/industry_knowledge.py``). Also carries the process-recommendation import
routes under ``/processes/recommendations``."""
import asyncio
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from app.config import settings
from app.dependencies import get_ai_client
from app.knowledge import distill, embed, ingest, retrieval, store
from app.knowledge.store import KnowledgeError

router = APIRouter(tags=["knowledge"])


class ItemBody(BaseModel):
    kind: str = "guidance"
    category: Optional[str] = None
    concept_id: Optional[str] = None
    title: str
    body: str
    tags: List[str] = Field(default_factory=list)
    audience: Optional[str] = None
    subject: str = "both"
    strength: Optional[str] = None
    conditions: List[Dict[str, Any]] = Field(default_factory=list)
    effect: Optional[Dict[str, Any]] = None
    layers: List[str] = Field(default_factory=list)
    rationale: Optional[str] = None
    status: str = "active"
    confidence: Optional[float] = None
    as_of: Optional[str] = None


class StatusBody(BaseModel):
    ids: List[int]
    status: str


class RetrieveBody(BaseModel):
    goal: str = ""
    concept_ids: List[str] = Field(default_factory=list)
    facts: Dict[str, Any] = Field(default_factory=dict)
    subject: Optional[str] = None
    include_proposed: bool = False


class MissingBody(BaseModel):
    document: Dict[str, Any] = Field(default_factory=dict)


async def _guard(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        result = fn(*args, **kwargs)
        return await result if asyncio.iscoroutine(result) else result
    except KnowledgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _found(item: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if item is None:
        raise HTTPException(status_code=404, detail="Knowledge item not found.")
    return item


# --------------------------------------------------------------------------- items
@router.get("/knowledge/items")
async def list_items(kind: Optional[str] = None, status: Optional[str] = None, category: Optional[str] = None,
                     concept_id: Optional[str] = None, source_id: Optional[int] = None,
                     limit: int = Query(5000, ge=1, le=10000)) -> Dict[str, Any]:
    items = await asyncio.to_thread(store.list_items, kind=kind, category=category, concept_id=concept_id,
                                    status=status, source_id=source_id, limit=limit)
    return {"items": items, "count": len(items)}


@router.post("/knowledge/items", status_code=201)
async def create_item(body: ItemBody) -> Dict[str, Any]:
    data = {**body.model_dump(exclude_none=True), "origin": "user"}
    return await _guard(asyncio.to_thread, store.create_item, data)


@router.post("/knowledge/items/status")
async def set_status(body: StatusBody) -> Dict[str, Any]:
    if body.status not in store.STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {', '.join(store.STATUSES)}.")

    def _apply() -> int:
        return sum(1 for i in body.ids if store.set_status(i, body.status))

    return {"updated": await asyncio.to_thread(_apply)}


@router.get("/knowledge/items/{item_id}")
async def get_item(item_id: int) -> Dict[str, Any]:
    return _found(await asyncio.to_thread(store.get_item, item_id))


@router.put("/knowledge/items/{item_id}")
async def update_item(item_id: int, body: Dict[str, Any]) -> Dict[str, Any]:
    _found(await asyncio.to_thread(store.get_item, item_id))
    return await _guard(asyncio.to_thread, store.update_item, item_id, body)


@router.delete("/knowledge/items/{item_id}")
async def delete_item(item_id: int) -> Dict[str, Any]:
    if not await asyncio.to_thread(store.delete_item, item_id):
        raise HTTPException(status_code=404, detail="Knowledge item not found.")
    return {"deleted": item_id}


@router.get("/knowledge/counts")
async def counts() -> Dict[str, Any]:
    return {"counts": await asyncio.to_thread(store.counts),
            "sources": len(await asyncio.to_thread(store.list_sources, "guidance"))}


@router.get("/knowledge/vocabulary")
async def vocabulary() -> Dict[str, Any]:
    return {"kinds": list(store.KINDS), "reference_categories": list(store.REFERENCE_CATEGORIES),
            "guidance_categories": list(store.GUIDANCE_CATEGORIES), "strengths": list(store.STRENGTHS),
            "audiences": list(store.AUDIENCES), "subjects": list(store.SUBJECTS), "statuses": list(store.STATUSES),
            "category_views": {k: list(v) for k, v in retrieval.CATEGORY_VIEWS.items()},
            "default_mode": settings.GUIDANCE_DEFAULT_MODE, "auto_approve": settings.GUIDANCE_AUTO_APPROVE,
            **distill.describe_vocabulary()}


# --------------------------------------------------------------------------- sources
@router.get("/knowledge/sources")
async def list_sources() -> Dict[str, Any]:
    rows = await asyncio.to_thread(store.list_sources, "guidance")
    return {"sources": rows, "count": len(rows)}


@router.post("/knowledge/sources", status_code=201)
async def add_source(file: Optional[UploadFile] = File(default=None), url: Optional[str] = Form(default=None),
                     text: Optional[str] = Form(default=None), title: Optional[str] = Form(default=None),
                     concept_id: Optional[str] = Form(default=None), library_id: Optional[str] = Form(default=None),
                     auto_approve: Optional[bool] = Form(default=None),
                     client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    data = filename = content_type = None
    if file is not None:
        data = await file.read()
        limit = int(settings.KNOWLEDGE_SOURCE_MAX_MB or 25)
        if len(data) > limit * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"The file is larger than {limit} MB.")
        filename, content_type = file.filename, file.content_type
    return await _guard(ingest.add_source, client, data=data, url=url, text=text, filename=filename,
                        content_type=content_type, title=title, concept_id=concept_id or None,
                        library_id=library_id or None, auto_approve=auto_approve)


@router.post("/knowledge/sources/{source_id}/distill")
async def redistill(source_id: int, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    if await asyncio.to_thread(store.get_source, source_id) is None:
        raise HTTPException(status_code=404, detail="Source not found.")
    return await _guard(ingest.distill_source, client, source_id)


@router.delete("/knowledge/sources/{source_id}")
async def delete_source(source_id: int, items: bool = True) -> Dict[str, Any]:
    if not await asyncio.to_thread(store.delete_source, source_id, items):
        raise HTTPException(status_code=404, detail="Source not found.")
    return {"deleted": source_id}


# --------------------------------------------------------------------------- retrieval and feedback
@router.post("/knowledge/retrieve")
async def retrieve(body: RetrieveBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.layers.knowledge_context_layer import view_min

    statuses = ("active", "proposed") if body.include_proposed else ("active",)
    candidates = await asyncio.to_thread(store.list_items, kind="guidance", statuses=statuses,
                                         audiences=("builder", "both"), embedding=True)
    vector = None
    if body.goal and any(c.get("embedding") for c in candidates):
        vector = await embed.embed_query(client, body.goal)
    chosen = await asyncio.to_thread(retrieval.select, body.goal, body.concept_ids or None, body.facts or None,
                                     body.subject, None, vector, int(settings.GUIDANCE_PACK_SIZE), candidates,
                                     "", None, view_min())
    pack = retrieval.build_pack(chosen, mode="preview")
    views = sorted((pack.get("views") or {}).keys())
    rendered = {v: retrieval.render(pack, v, limit=int(settings.GUIDANCE_VIEW_SIZE)) for v in views}
    items = [{k: v for k, v in i.items() if k != "embedding"} for i in pack.get("items") or chosen]
    return {"items": items, "views": pack.get("views") or {}, "rendered": rendered, "embedding_used": vector is not None}


@router.get("/knowledge/feedback")
async def feedback() -> Dict[str, Any]:
    items = await asyncio.to_thread(store.list_items, kind="guidance")
    # Usage counters live under "stats" in store.to_dict.
    def _stat(i: Dict[str, Any], key: str) -> int:
        return int((i.get("stats") or {}).get(key) or 0)

    used = [i for i in items if _stat(i, "used") or _stat(i, "rolled_back_builds")]
    used.sort(key=lambda i: (-_stat(i, "rolled_back_builds"), -_stat(i, "used")))
    return {"items": used, "count": len(used), "rollback_threshold": store.UNHELPFUL_ROLLBACKS}


@router.post("/knowledge/embed")
async def embed_all(client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    return {"embedded": await embed.embed_missing(client)}


# --------------------------------------------------------------------------- process recommendations
@router.post("/processes/recommendations/import")
async def import_recommendations(file: Optional[UploadFile] = File(default=None),
                                 content: Optional[str] = Form(default=None),
                                 domain_id: Optional[str] = Form(default=None),
                                 save: bool = Form(default=True)) -> Dict[str, Any]:
    from app.process import recommendations

    if file is None and not (content or "").strip():
        raise HTTPException(status_code=400, detail="Send a file or the JSON content.")
    raw: Any = (await file.read()).decode("utf-8", errors="replace") if file is not None else content
    filename = file.filename if file is not None else None
    try:
        result = await asyncio.to_thread(recommendations.import_recommendations, raw, domain_id or None, filename, save)
    except (recommendations.ImportError_, KnowledgeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if save:
        for entry in result.get("entries") or result.get("imported") or []:
            if isinstance(entry, dict):
                entry.pop("document", None)
    return result


@router.post("/processes/recommendations/missing")
async def missing_attributes(body: MissingBody) -> Dict[str, Any]:
    from app.process import recommendations

    doc = body.document
    if isinstance(doc, str):
        doc = json.loads(doc)
    return {"missing": recommendations.missing_attributes(doc),
            "required": [{"path": p, "why": why} for p, why in recommendations.REQUIRED_FOR_MAPPING]}
