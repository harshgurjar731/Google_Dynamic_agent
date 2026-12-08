"""HTTP API for the Industry knowledge page: the domain tree, items, documents, the
planning preview and the structured pack template. Industry knowledge is reference
knowledge filed on the domain tree (industry → domain → subdomain); it replaces the old
``/ontology/knowledge*`` routes. ``KnowledgeError`` and ``NodeError`` become 400, an
unknown item or source 404 and an oversized upload 413."""
import asyncio
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from app.dependencies import get_ai_client
from app.knowledge import embed, industry, industry_ingest, store
from app.knowledge.store import KnowledgeError

router = APIRouter(prefix="/industry-knowledge", tags=["industry-knowledge"])

WHAT_TO_UPLOAD = {
    "accepted": ["Regulations and regulator handbooks", "Industry standards", "Business rules and policies",
                 "Metrics and their definitions", "Known risks", "Industry processes", "Glossaries"],
    "elsewhere": [
        {"kind": "process_document", "where": "Processes", "path": "/processes",
         "why": "How your organisation runs one process belongs on the Processes page."},
        {"kind": "build_guidance", "where": "Knowledge", "path": "/knowledge",
         "why": "How to build agents and workflows belongs in build guidance."},
        {"kind": "data", "where": "a document library or a workflow input",
         "why": "Records and tables of values are data, not knowledge."},
    ],
    "formats": ["PDF", "Word", "PowerPoint", "HTML", "Markdown", "text", "a web page URL",
                f"a structured pack ({industry_ingest.PACK_FORMAT}) as JSON, YAML or CSV"],
}


class NodeError(ValueError):
    """The node cannot hold industry knowledge."""


class ItemBody(BaseModel):
    concept_id: str
    title: str
    body: str
    category: str = "definition"
    strength: Optional[str] = "may"
    jurisdiction: Optional[str] = "global"
    as_of: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    status: str = "active"
    source_page: Optional[int] = None


class ItemPatch(BaseModel):
    concept_id: Optional[str] = None
    title: Optional[str] = None
    body: Optional[str] = None
    category: Optional[str] = None
    strength: Optional[str] = None
    jurisdiction: Optional[str] = None
    as_of: Optional[str] = None
    tags: Optional[List[str]] = None
    status: Optional[str] = None


class StatusBody(BaseModel):
    ids: List[int]
    status: str
    rationale: Optional[str] = None


class PreviewBody(BaseModel):
    goal: str = ""
    concept_ids: List[str] = Field(default_factory=list)
    process_text: str = ""
    code_text: str = ""


def _check(concept_id: Optional[str]) -> None:
    problem = industry.check_node(concept_id)
    if problem:
        raise NodeError(problem)


async def _guard(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        result = fn(*args, **kwargs)
        return await result if asyncio.iscoroutine(result) else result
    except (KnowledgeError, NodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


def _reference(item: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if item is None or item.get("kind") != "reference":
        raise LookupError("Industry knowledge item not found.")
    return item


def _decorate(items: List[Dict[str, Any]], relations: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    out = []
    for it in items:
        cid = it.get("concept_id") or ""
        row = {**it, "path": industry.path_label(cid), "level": industry._depth(cid)}
        row.pop("embedding", None)
        if relations is not None:
            row["relation"] = (relations.get(cid) or ("exact", 0))[0]
        out.append(row)
    return out


# --------------------------------------------------------------------------- config and tree
@router.get("/config")
async def config() -> Dict[str, Any]:
    s = industry.setting
    return {
        "settings": {"mode": s("INDUSTRY_KNOWLEDGE_MODE", "auto"), "pack_size": s("INDUSTRY_PACK_SIZE", 20),
                     "view_size": s("INDUSTRY_VIEW_SIZE", 6), "body_chars": s("INDUSTRY_BODY_CHARS", 700),
                     "include_narrower": s("INDUSTRY_INCLUDE_NARROWER", True),
                     "jurisdictions": [j.strip().upper() for j in str(s("INDUSTRY_JURISDICTIONS", "") or "").split(",")
                                       if j.strip()],
                     "in_codegen": s("INDUSTRY_IN_CODEGEN", True), "code_items": s("INDUSTRY_CODE_ITEMS", 6),
                     "auto_approve": s("INDUSTRY_AUTO_APPROVE", False),
                     "source_max_mb": s("INDUSTRY_SOURCE_MAX_MB", 25), "max_excerpts": s("INDUSTRY_MAX_EXCERPTS", 40)},
        "categories": [{"id": c, "label": industry._CATEGORY_LABEL.get(c, c.replace("_", " ").title()),
                        "views": list(industry.CATEGORY_VIEWS.get(c, ()))} for c in store.INDUSTRY_CATEGORIES],
        "forces": [{"id": k, "label": v} for k, v in industry.FORCE_LABEL.items() if k],
        "statuses": list(store.STATUSES),
        "what_to_upload": {**WHAT_TO_UPLOAD, "max_mb": s("INDUSTRY_SOURCE_MAX_MB", 25),
                           "max_excerpts": s("INDUSTRY_MAX_EXCERPTS", 40)},
    }


def _tree() -> Dict[str, Any]:
    from app.catalog import store as catalog
    from app.catalog.vocab import SYSTEM_DOMAIN

    concepts = [c for c in catalog.list_concepts("domain")
                if c["id"] != SYSTEM_DOMAIN and not c["id"].startswith(SYSTEM_DOMAIN + ".")]
    counts = store.industry_counts_by_concept()
    nodes = []
    totals = {s: 0 for s in store.STATUSES}
    for c in concepts:
        own = counts.get(c["id"], {})
        for k, v in own.items():
            totals[k] = totals.get(k, 0) + v
        below = sum((counts.get(d, {}).get("active", 0)) for d in catalog.descendants(c["id"], include_self=False))
        nodes.append({"id": c["id"], "label": c.get("label"), "parent_id": c.get("parent_id"),
                      "level": c.get("level", 0), "path": industry.path_label(c["id"]),
                      "counts": {"active": own.get("active", 0), "proposed": own.get("proposed", 0),
                                 "conflicting": own.get("conflicting", 0), "retired": own.get("retired", 0),
                                 "approved_below": below}})
    return {"nodes": nodes, "totals": totals, "sources": len(store.list_sources(purpose="industry"))}


@router.get("/tree")
async def tree() -> Dict[str, Any]:
    return await asyncio.to_thread(_tree)


# --------------------------------------------------------------------------- items
def _items(node: Optional[str], inherit: bool, below: bool, status: Optional[str], category: Optional[str]) \
        -> Dict[str, Any]:
    items = store.list_items(kind="reference", status=status, category=category)
    if not node:
        return {"items": _decorate(items), "count": len(items)}
    _check(node)
    relations = industry.scope([node], narrower=below)
    if not inherit:
        relations = {k: v for k, v in relations.items() if v[0] != "inherited"}
    chosen = [i for i in items if (i.get("concept_id") or "") in relations]
    rows = _decorate(chosen, relations)
    order = {"exact": 0, "inherited": 1, "narrower": 2}
    rows.sort(key=lambda r: (order.get(r.get("relation"), 3), r.get("path") or "", r.get("title") or ""))
    return {"items": rows, "count": len(rows), "node": {"id": node, "path": industry.path_label(node)}}


@router.get("/items")
async def list_items(node: Optional[str] = None, inherit: bool = True, below: bool = False,
                     status: Optional[str] = None, category: Optional[str] = None) -> Dict[str, Any]:
    return await _guard(asyncio.to_thread, _items, node, inherit, below, status, category)


async def _embed_item(client: Any, item: Dict[str, Any]) -> None:
    try:
        vectors = await embed.embed_texts(client, [embed.item_text(item)])
        if vectors:
            await asyncio.to_thread(store.set_embedding, item["id"], vectors[0])
    except Exception:  # noqa: BLE001 - embedding is best effort; embed_missing catches up
        pass


@router.post("/items", status_code=201)
async def create_item(body: ItemBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    def _create() -> Dict[str, Any]:
        _check(body.concept_id)
        data = body.model_dump(exclude_none=True)
        return store.create_item({**data, "kind": "reference", "audience": "builder"})

    item = await _guard(asyncio.to_thread, _create)
    await _embed_item(client, item)
    return _decorate([item])[0]


@router.put("/items/{item_id}")
async def update_item(item_id: int, body: ItemPatch, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)

    def _update() -> Dict[str, Any]:
        _reference(store.get_item(item_id))
        if "concept_id" in changes:
            _check(changes["concept_id"])
        return store.update_item(item_id, changes)

    item = await _guard(asyncio.to_thread, _update)
    if {"title", "body"} & set(changes):
        await _embed_item(client, item)
    return _decorate([item])[0]


@router.delete("/items/{item_id}")
async def delete_item(item_id: int) -> Dict[str, Any]:
    def _delete() -> bool:
        _reference(store.get_item(item_id))
        return store.delete_item(item_id)

    await _guard(asyncio.to_thread, _delete)
    return {"deleted": item_id}


@router.post("/items/status")
async def set_status(body: StatusBody) -> Dict[str, Any]:
    if body.status not in store.STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {', '.join(store.STATUSES)}.")

    def _apply() -> Dict[str, Any]:
        changed, skipped = [], []
        for item_id in body.ids:
            item = store.get_item(item_id)
            if item is None or item.get("kind") != "reference":
                skipped.append(item_id)
                continue
            if store.set_status(item_id, body.status, body.rationale):
                changed.append(item_id)
        return {"changed": changed, "skipped": skipped, "status": body.status}

    return await _guard(asyncio.to_thread, _apply)


@router.get("/items/{item_id}/usage")
async def item_usage(item_id: int) -> Dict[str, Any]:
    from app.process import store as pstore

    def _usage() -> List[Dict[str, Any]]:
        item = _reference(store.get_item(item_id))
        ref = f"industry:{item_id}"
        rows = pstore.usage(concept_ids=[item.get("concept_id")] if item.get("concept_id") else None,
                            source_type="industry", limit=500)
        return [r for r in rows if ref in str(r.get("element") or "") or str(item_id) == str(r.get("element"))] \
            or rows

    rows = await _guard(asyncio.to_thread, _usage)
    return {"usage": rows, "count": len(rows)}


# --------------------------------------------------------------------------- sources
@router.get("/sources")
async def list_sources() -> Dict[str, Any]:
    rows = await asyncio.to_thread(store.list_sources, "industry")
    return {"sources": rows, "count": len(rows)}


@router.post("/sources", status_code=201)
async def add_source(concept_id: str = Form(...), file: Optional[UploadFile] = File(default=None),
                     url: Optional[str] = Form(default=None), text: Optional[str] = Form(default=None),
                     title: Optional[str] = Form(default=None), jurisdiction: Optional[str] = Form(default=None),
                     client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    data = None
    filename = content_type = None
    if file is not None:
        data = await file.read()
        limit = int(industry.setting("INDUSTRY_SOURCE_MAX_MB", 25))
        if len(data) > limit * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"The file is larger than {limit} MB.")
        filename, content_type = file.filename, file.content_type
    return await _guard(industry_ingest.add_source, client, concept_id, data=data, filename=filename, url=url,
                        text=text, title=title, jurisdiction=jurisdiction, content_type=content_type)


@router.post("/sources/{source_id}/distill")
async def redistill(source_id: int, jurisdiction: str = Query("global"),
                    client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    src = await asyncio.to_thread(store.get_source, source_id)
    if src is None or src.get("purpose") != "industry":
        raise HTTPException(status_code=404, detail="Industry source not found.")
    return await _guard(industry_ingest.distil_source, client, source_id, jurisdiction=jurisdiction)


@router.delete("/sources/{source_id}")
async def delete_source(source_id: int, items: bool = True) -> Dict[str, Any]:
    src = await asyncio.to_thread(store.get_source, source_id)
    if src is None or src.get("purpose") != "industry":
        raise HTTPException(status_code=404, detail="Industry source not found.")
    await asyncio.to_thread(store.delete_source, source_id, items)
    return {"deleted": source_id}


# --------------------------------------------------------------------------- preview and template
@router.post("/preview")
async def preview(body: PreviewBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.catalog.match import scope_for_goal

    concept_ids = list(body.concept_ids)
    scope = None
    if not concept_ids:
        scope = await asyncio.to_thread(scope_for_goal, body.goal)
        concept_ids = [d["id"] for d in scope.get("domains") or []]
    pack = await industry.resolve(client, body.goal, concept_ids,
                                  {"text": body.process_text} if body.process_text else None)
    views = sorted({v for vs in industry.CATEGORY_VIEWS.values() for v in vs if v != "code"})
    planning = {v: industry.render(pack, v) for v in views}
    code = industry.code_items(pack, body.code_text or body.goal)
    return {"scope": scope, "concept_ids": concept_ids, "pack": industry.to_event(pack),
            "planning": {v: t for v, t in planning.items() if t}, "code_items": code,
            "code_text": industry.render_for_code(code) if code else ""}


@router.get("/template")
async def template(format: str = Query("json", pattern="^(json|yaml|csv)$"),  # noqa: A002
                   node: Optional[str] = None) -> Response:
    if format == "csv":
        return PlainTextResponse(industry_ingest.pack_template_csv(), media_type="text/csv",
                                 headers={"Content-Disposition": 'attachment; filename="industry-pack.csv"'})
    pack = industry_ingest.pack_template(node)
    if format == "yaml":
        import yaml

        return PlainTextResponse(yaml.safe_dump(pack, sort_keys=False, allow_unicode=True),
                                 media_type="application/yaml",
                                 headers={"Content-Disposition": 'attachment; filename="industry-pack.yaml"'})
    return Response(json.dumps(pack, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="industry-pack.json"'})
