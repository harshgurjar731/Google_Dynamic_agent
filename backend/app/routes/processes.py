"""The process-knowledge API (Processes page, the Settings template section, and the
upload/picker on the orchestration pages): the industry → domain → subdomain → process
→ subprocess tree, JSON process documents filed under processes (versioned, validated
against scoped templates, with AI fix and draft), the templates, document usage, and
goal → process resolution. Most heavy work runs in ``asyncio.to_thread``.

The recommendations routes on the same prefix live in ``routes/knowledge.py``."""
import asyncio
import json
import re
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.catalog import store as cstore
from app.catalog.store import VocabularyError
from app.catalog.vocab import SYSTEM_DOMAIN, ConceptLinkPredicate
from app.config import settings
from app.dependencies import get_ai_client
from app.process import classifier, resolver, templates, validation
from app.process import store as pstore
from app.services import delete_rules

router = APIRouter(prefix="/processes", tags=["processes"])

LEVELS = ("industry", "domain", "subdomain", "process", "subprocess")
_SOURCES = ("upload", "ai_fixed", "ai_drafted", "orchestration")
_TEMPLATE_PREVIEW_MAX = 10 * 1024 * 1024


# --------------------------------------------------------------------------- models
class NodeCreate(BaseModel):
    level: str
    label: str = Field(min_length=1, max_length=120)
    parent_id: Optional[str] = None
    definition: str = ""
    synonyms: List[str] = Field(default_factory=list)
    id: Optional[str] = None


class NodePatch(BaseModel):
    label: Optional[str] = Field(default=None, max_length=120)
    definition: Optional[str] = None
    synonyms: Optional[List[str]] = None
    domain_id: Optional[str] = None


class DocumentJson(BaseModel):
    content: Any
    filename: Optional[str] = None
    source: str = "upload"
    replace_id: Optional[int] = None
    template_id: Optional[int] = None


class UnfiledJson(BaseModel):
    content: Any
    filename: Optional[str] = None
    source: str = "orchestration"
    concept_id: Optional[str] = None
    classify_as: Optional[str] = None
    goal: Optional[str] = None
    template_id: Optional[int] = None


class FileBody(BaseModel):
    concept_id: str


class FixRequest(BaseModel):
    document_id: Optional[int] = None
    raw: Any = None
    concept_id: Optional[str] = None
    template_id: Optional[int] = None
    goal: Optional[str] = None
    classify_as: Optional[str] = None


class DraftRequest(BaseModel):
    text: str = Field(min_length=20, max_length=60000)
    concept_id: Optional[str] = None
    template_id: Optional[int] = None
    classify_as: Optional[str] = None


class ClassifyRequest(BaseModel):
    content: Any = None
    goal: Optional[str] = None
    classify_as: Optional[str] = None


class TemplateCreate(BaseModel):
    model_config = {"populate_by_name": True}

    name: str = Field(min_length=1, max_length=200)
    schema_: Dict[str, Any] = Field(alias="schema")
    example: Any = None
    kind: str = "schema"
    description: str = ""
    make_default: bool = True
    concept_id: Optional[str] = None


# --------------------------------------------------------------------------- helpers
def _guard(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except HTTPException:
        raise
    except VocabularyError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'\""))
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))


async def _run(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    return await asyncio.to_thread(_guard, fn, *args, **kwargs)


async def _read(file: UploadFile) -> bytes:
    """At most max+1 bytes: enough for the validator to say "too large"."""
    return await file.read(int(settings.PROCESS_DOC_MAX_KB) * 1024 + 1)


def _slug(text: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_") or "node")[:48].strip("_") or "node"


def _unique_id(base: str) -> str:
    if cstore.get_concept(base) is None:
        return base
    n = 2
    while cstore.get_concept(f"{base}_{n}") is not None:
        n += 1
    return f"{base}_{n}"


def _level_of(concept: Dict[str, Any]) -> str:
    if concept["scheme_id"] == "process":
        return "process" if concept.get("level", 0) == 0 else "subprocess"
    return ("industry", "domain", "subdomain")[min(concept.get("level", 0), 2)]


def _concept_or_404(cid: str) -> Dict[str, Any]:
    c = cstore.get_concept(cid)
    if c is None:
        raise LookupError(f"Concept '{cid}' not found.")
    return c


def _path(cid: Optional[str]) -> List[Dict[str, Any]]:
    if not cid:
        return []
    out = []
    for pid in cstore.tree_path(cid):
        c = cstore.get_concept(pid)
        if c:
            out.append({"id": c["id"], "label": c["label"], "level": _level_of(c)})
    return out


def _classification(raw: Any, goal: Optional[str], classify_as: Optional[str]) -> Dict[str, Any]:
    return classifier.classify(raw, goal=goal, chosen=classify_as)


def _template_summary(t: Dict[str, Any]) -> Dict[str, Any]:
    return {k: t.get(k) for k in ("id", "name", "version", "concept_id", "scope_path", "builtin", "inherited",
                                  "applies_to")}


def _template_target(raw: Any, concept_id: Optional[str], template_id: Optional[int], goal: Optional[str],
                     classify_as: Optional[str]) -> Dict[str, Any]:
    if template_id:
        t = templates.find_template(int(template_id))
        if t is None:
            raise LookupError(f"Template {template_id} not found.")
        return t
    if concept_id:
        return templates.template_for(concept_id)
    return pstore.template_for_document(None, _classification(raw, goal, classify_as))


def _scope_id(value: str) -> Optional[str]:
    return None if value in ("global", "default", "") else value


# --------------------------------------------------------------------------- config and tree
@router.get("/config")
def config() -> Dict[str, Any]:
    t = templates.default_template()
    return {"default_enabled": bool(settings.PROCESS_KNOWLEDGE_DEFAULT), "max_kb": settings.PROCESS_DOC_MAX_KB,
            "min_score": settings.PROCESS_MATCH_MIN_SCORE,
            "template": {"id": t.get("id"), "name": t.get("name"), "version": t.get("version")},
            "levels": list(LEVELS)}


def _tree() -> Dict[str, Any]:
    system = set(cstore.descendants(SYSTEM_DOMAIN))
    domains = [c for c in cstore.list_concepts("domain") if c["id"] not in system]
    processes = cstore.list_concepts("process")
    counts = pstore.documents_by_concept_counts()
    usage = pstore.usage_summary()
    empty_docs = {"total": 0, "valid": 0, "invalid": 0, "stale": 0, "active_id": None, "active_version": None}
    empty_use = {"agents": 0, "workflows": 0, "last_used": None}
    for d in domains:
        d["level_name"] = _level_of(d)
    for p in processes:
        p["level_name"] = _level_of(p)
        root = cstore.tree_path(p["id"])[0] if p.get("parent_id") else p["id"]
        p["domain_id"] = cstore.domain_of(root)
        p["documents"] = {**empty_docs, **(counts.get(p["id"]) or {})}
        p["usage"] = {**empty_use, **(usage.get(p["id"]) or {})}
    return {"domains": domains, "processes": processes}


@router.get("/tree")
async def tree() -> Dict[str, Any]:
    return await _run(_tree)


def _industries() -> List[Dict[str, Any]]:
    data = _tree()
    domains, processes = data["domains"], data["processes"]
    by_id = {d["id"]: d for d in domains}
    cards = []
    for ind in (d for d in domains if not d.get("parent_id")):
        under = set(cstore.descendants(ind["id"]))
        doms = [d for d in domains if d["id"] in under and d["id"] != ind["id"]]
        procs = [p for p in processes if p.get("domain_id") in under
                 or (p.get("parent_id") and cstore.domain_of(cstore.tree_path(p["id"])[0]) in under)]
        docs = [p["documents"] for p in procs]
        uses = [p["usage"] for p in procs]
        last = max((u["last_used"] for u in uses if u.get("last_used")), default=None)
        cards.append({
            "id": ind["id"], "label": ind["label"], "definition": ind.get("definition") or "",
            "domains": sum(1 for d in doms if by_id[d["id"]].get("level", 0) == 1),
            "subdomains": sum(1 for d in doms if by_id[d["id"]].get("level", 0) >= 2),
            "processes": sum(1 for p in procs if p["level_name"] == "process"),
            "subprocesses": sum(1 for p in procs if p["level_name"] == "subprocess"),
            "documents": sum(d["total"] for d in docs), "valid_documents": sum(d["valid"] for d in docs),
            "needs_attention": sum(d["invalid"] + d["stale"] for d in docs),
            "agents": sum(u["agents"] for u in uses), "workflows": sum(u["workflows"] for u in uses),
            "last_used": last})
    cards.sort(key=lambda c: (c["label"] or "").lower())
    return cards


@router.get("/industries")
async def industries() -> Dict[str, Any]:
    return {"industries": await _run(_industries)}


# --------------------------------------------------------------------------- concepts
def _create_node(body: NodeCreate) -> Dict[str, Any]:
    level = body.level
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}.")
    slug = _slug(body.id or body.label)
    parent = _concept_or_404(body.parent_id) if body.parent_id else None
    if level == "industry":
        if parent is not None:
            raise ValueError("An industry is a root: it has no parent.")
        cid = _unique_id(f"domain.{slug}")
        return cstore.create_concept(cid, "domain", body.label, None, body.definition, body.synonyms)
    if parent is None:
        raise ValueError(f"A {level} needs a parent.")
    plevel = _level_of(parent)
    if level in ("domain", "subdomain"):
        want = "industry" if level == "domain" else "domain"
        if plevel != want:
            raise ValueError(f"A {level} is filed under a{'n' if want == 'industry' else ''} {want}, not a {plevel}.")
        cid = _unique_id(f"{parent['id']}.{slug}")
        return cstore.create_concept(cid, "domain", body.label, parent["id"], body.definition, body.synonyms)
    if level == "process":
        if plevel == "industry":
            raise ValueError("A process is filed under a domain or subdomain, not directly under an industry.")
        if plevel not in ("domain", "subdomain"):
            raise ValueError(f"A process is filed under a domain or subdomain, not a {plevel}.")
        tail = parent["id"][len("domain."):] if parent["id"].startswith("domain.") else parent["id"]
        cid = _unique_id(f"process.{tail}.{slug}")
        created = cstore.create_concept(cid, "process", body.label, None, body.definition, body.synonyms)
        try:
            if not cstore.link_concepts(cid, parent["id"], ConceptLinkPredicate.PART_OF_DOMAIN.value):
                raise RuntimeError("The process could not be linked to its domain.")
        except Exception:
            cstore.delete_concept(cid, cascade=True)
            raise
        return {**created, "domain_id": parent["id"]}
    if plevel != "process":
        raise ValueError(f"A subprocess is filed under a process, not a {plevel}.")
    cid = _unique_id(f"{parent['id']}.{slug}")
    return cstore.create_concept(cid, "process", body.label, parent["id"], body.definition, body.synonyms)


@router.post("/concepts", status_code=201)
async def create_node(body: NodeCreate) -> Dict[str, Any]:
    return await _run(_create_node, body)


def _node(cid: str) -> Dict[str, Any]:
    c = _concept_or_404(cid)
    level = _level_of(c)
    out: Dict[str, Any] = {**c, "level_name": level, "path": _path(cid),
                           "children": [cstore.get_concept(k) for k in cstore.tree_children(cid)],
                           "usage_counts": cstore.concept_usage(cid), "template": _template_summary(
                               templates.template_for(cid))}
    out["children"] = [k for k in out["children"] if k]
    if c["scheme_id"] == "process":
        root = cstore.tree_path(cid)[0]
        out["domain_id"] = cstore.domain_of(root)
        out["documents"] = pstore.list_documents(concept_id=cid)
        out["usage"] = pstore.usage(concept_ids=[cid], limit=200)
    else:
        out["processes"] = [cstore.get_concept(p) for p in cstore.processes_under([cid], include_ancestors=False)]
    return out


@router.get("/concepts/{cid}")
async def get_node(cid: str) -> Dict[str, Any]:
    return await _run(_node, cid)


def _patch_node(cid: str, body: NodePatch) -> Dict[str, Any]:
    c = _concept_or_404(cid)
    if body.domain_id is not None:
        if c["scheme_id"] != "process" or c.get("parent_id"):
            raise ValueError("Only a top-level process can move to another domain.")
        target = _concept_or_404(body.domain_id)
        if target["scheme_id"] != "domain" or _level_of(target) == "industry":
            raise ValueError("Move a process under a domain or subdomain.")
        old = cstore.domain_of(cid)
        if old and old != body.domain_id:
            cstore.unlink_concepts(cid, old, ConceptLinkPredicate.PART_OF_DOMAIN.value)
        cstore.link_concepts(cid, body.domain_id, ConceptLinkPredicate.PART_OF_DOMAIN.value)
    if body.label is not None or body.definition is not None or body.synonyms is not None:
        cstore.update_concept(cid, label=body.label, definition=body.definition, synonyms=body.synonyms)
    return _node(cid)


@router.patch("/concepts/{cid}")
async def patch_node(cid: str, body: NodePatch) -> Dict[str, Any]:
    return await _run(_patch_node, cid, body)


def _delete_node(cid: str, cascade: bool) -> Dict[str, Any]:
    ids = cstore.tree_descendants(cid) if cascade else [cid]
    result = cstore.delete_concept(cid, cascade)
    result["neo4j"] = delete_rules.forget_concepts_in_neo4j(ids)
    return result


@router.delete("/concepts/{cid}")
async def delete_node(cid: str, cascade: bool = False) -> Dict[str, Any]:
    return await _run(_delete_node, cid, cascade)


# --------------------------------------------------------------------------- documents
def _save(raw: Any, concept_id: Optional[str], filename: Optional[str], source: str, template_id: Optional[int],
          replace_id: Optional[int], classification: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if source not in _SOURCES:
        raise ValueError(f"source must be one of {', '.join(_SOURCES)}.")
    if concept_id:
        _concept_or_404(concept_id)
    return pstore.save_document(raw, concept_id, filename, source, template_id, replace_id, classification)


@router.post("/concepts/{cid}/documents", status_code=201)
async def upload_to_concept(cid: str, file: UploadFile = File(...), template_id: Optional[int] = Form(default=None),
                            replace_id: Optional[int] = Form(default=None)) -> Dict[str, Any]:
    raw = await _read(file)
    return await _run(_save, raw, cid, file.filename, "upload", template_id, replace_id)


@router.post("/concepts/{cid}/documents/json", status_code=201)
async def json_to_concept(cid: str, body: DocumentJson) -> Dict[str, Any]:
    return await _run(_save, body.content, cid, body.filename, body.source, body.template_id, body.replace_id)


def _save_unfiled(raw: Any, filename: Optional[str], source: str, concept_id: Optional[str],
                  classify_as: Optional[str], goal: Optional[str], template_id: Optional[int]) -> Dict[str, Any]:
    if concept_id:
        return _save(raw, concept_id, filename, source, template_id, None)
    classification = _classification(raw, goal, classify_as)
    out = _save(raw, None, filename, source, template_id, None, classification)
    return {**out, "classification": classification}


@router.post("/documents", status_code=201)
async def upload_unfiled(file: UploadFile = File(...), concept_id: Optional[str] = Form(default=None),
                         classify_as: Optional[str] = Form(default=None), goal: Optional[str] = Form(default=None),
                         template_id: Optional[int] = Form(default=None)) -> Dict[str, Any]:
    raw = await _read(file)
    return await _run(_save_unfiled, raw, file.filename, "orchestration", concept_id or None, classify_as, goal,
                      template_id)


@router.post("/documents/json", status_code=201)
async def json_unfiled(body: UnfiledJson) -> Dict[str, Any]:
    return await _run(_save_unfiled, body.content, body.filename, body.source, body.concept_id, body.classify_as,
                      body.goal, body.template_id)


def _validate(raw: Any, concept_id: Optional[str], template_id: Optional[int], goal: Optional[str],
              classify_as: Optional[str]) -> Dict[str, Any]:
    template = _template_target(raw, concept_id, template_id, goal, classify_as)
    report = validation.validate(raw, template, concept_id=concept_id or template.get("applies_to"))
    return {"report": validation.public_report(report), "template": _template_summary(template)}


@router.post("/validate")
async def validate(file: UploadFile = File(...), concept_id: Optional[str] = Form(default=None),
                   template_id: Optional[int] = Form(default=None), goal: Optional[str] = Form(default=None),
                   classify_as: Optional[str] = Form(default=None)) -> Dict[str, Any]:
    raw = await _read(file)
    return await _run(_validate, raw, concept_id or None, template_id, goal, classify_as)


@router.post("/classify")
async def classify(body: ClassifyRequest) -> Dict[str, Any]:
    def _go() -> Dict[str, Any]:
        c = _classification(body.content, body.goal, body.classify_as)
        return {"classification": c,
                "template": _template_summary(pstore.template_for_document(None, c))}

    return await _run(_go)


@router.get("/documents")
async def list_documents(concept_id: Optional[str] = None, unfiled: bool = False) -> Dict[str, Any]:
    rows = await _run(pstore.list_documents, concept_id=concept_id, unfiled=unfiled)
    return {"documents": rows, "count": len(rows)}


def _get_document(doc_id: int) -> Dict[str, Any]:
    doc = pstore.get_document(doc_id)
    if doc is None:
        raise LookupError(f"Process document {doc_id} not found.")
    path = _path(doc.get("concept_id"))
    return {**doc, "path": path or "Unfiled upload"}


@router.get("/documents/{doc_id}")
async def get_document(doc_id: int) -> Dict[str, Any]:
    return await _run(_get_document, doc_id)


@router.get("/documents/{doc_id}/download")
async def download_document(doc_id: int) -> Response:
    doc = await _run(_get_document, doc_id)
    body = doc.get("content") if doc.get("content") is not None else doc.get("raw") or ""
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, indent=2)
    name = f"{_slug(doc.get('title') or 'process')}_v{doc.get('version') or 1}.json"
    return Response(text, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _reupload(doc_id: int, raw: Any, filename: Optional[str]) -> Dict[str, Any]:
    existing = pstore.get_document(doc_id, content=False)
    if existing is None:
        raise LookupError(f"Process document {doc_id} not found.")
    cid = existing.get("concept_id")
    if existing.get("status") == "valid":  # never overwrite a valid document: a new version instead
        return pstore.save_document(raw, cid, filename or existing.get("filename"), "upload")
    classification = None if cid else _classification(raw, None, None)
    return pstore.save_document(raw, cid, filename or existing.get("filename"), existing.get("source") or "upload",
                                None, doc_id, classification)


@router.put("/documents/{doc_id}")
async def reupload(doc_id: int, file: UploadFile = File(...)) -> Dict[str, Any]:
    raw = await _read(file)
    return await _run(_reupload, doc_id, raw, file.filename)


@router.post("/documents/{doc_id}/activate")
async def activate(doc_id: int) -> Dict[str, Any]:
    return await _run(pstore.activate, doc_id)


@router.post("/documents/{doc_id}/file")
async def file_document(doc_id: int, body: FileBody) -> Dict[str, Any]:
    await _run(_concept_or_404, body.concept_id)
    return await _run(pstore.file_document, doc_id, body.concept_id)


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: int, force: bool = False) -> Dict[str, Any]:
    if not await _run(pstore.delete_document, doc_id, force):
        raise HTTPException(status_code=404, detail="Process document not found.")
    return {"deleted": doc_id}


# --------------------------------------------------------------------------- AI fix and draft
@router.post("/fix")
async def fix(body: FixRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.process import ai

    raw, concept_id = body.raw, body.concept_id
    if body.document_id is not None:
        doc = await _run(_get_document, body.document_id)
        raw = doc.get("raw") or doc.get("content")
        concept_id = concept_id or doc.get("concept_id")
        template = await _run(lambda: templates.find_template(doc["template_id"]) if doc.get("template_id") else None)
    else:
        template = None
    if raw in (None, ""):
        raise HTTPException(status_code=422, detail="Send document_id or raw.")
    if template is None:
        template = await _run(_template_target, raw, concept_id, body.template_id, body.goal, body.classify_as)
    try:
        return await ai.fix(client, raw, template, concept_id or template.get("applies_to"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"The AI fix could not be completed: {exc}")


@router.post("/draft")
async def draft(body: DraftRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.process import ai

    template = await _run(_template_target, body.text, body.concept_id, body.template_id, body.text,
                          body.classify_as)
    try:
        return await ai.draft(client, body.text, template, body.concept_id or template.get("applies_to"))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"The AI draft could not be completed: {exc}")


# --------------------------------------------------------------------------- templates
@router.get("/templates")
async def list_templates(concept_id: Optional[str] = None, all: bool = False) -> Dict[str, Any]:  # noqa: A002
    return {"templates": await _run(templates.list_templates, concept_id, all)}


@router.get("/templates/scopes")
async def template_scopes() -> Dict[str, Any]:
    def _go() -> List[Dict[str, Any]]:
        rows = templates.scopes()
        for r in rows:
            cid = r.get("concept_id")
            ids = cstore.tree_descendants(cid) if cid else None
            r["documents"] = len(pstore.list_documents(concept_ids=ids)) if ids else len(pstore.list_documents())
        return rows

    return {"scopes": await _run(_go)}


def _template_for(cid: str) -> Dict[str, Any]:
    scope = _scope_id(cid)
    t = templates.template_for(scope)
    return {**t, "applies_to_path": templates.scope_path(scope),
            "own_versions": templates.list_templates(scope) if scope else templates.list_templates(None)}


@router.get("/templates/for/{cid}")
async def template_for(cid: str) -> Dict[str, Any]:
    return await _run(_template_for, cid)


def _download(template: Dict[str, Any], kind: str) -> Response:
    if kind not in ("blank", "example", "schema"):
        raise HTTPException(status_code=422, detail="kind must be blank, example or schema.")
    payload = templates.download_payload(template, kind)
    name = f"{_slug(template.get('name') or 'template')}_v{template.get('version') or 1}_{kind}.json"
    return Response(json.dumps(payload, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/templates/for/{cid}/download")
async def template_for_download(cid: str, kind: str = "schema") -> Response:
    t = await _run(templates.template_for, _scope_id(cid))
    return _download(t, kind)


@router.post("/templates/scope/{cid}/clear")
async def clear_scope(cid: str) -> Dict[str, Any]:
    def _go() -> Dict[str, Any]:
        scope = _scope_id(cid)
        cleared = templates.clear_scope(scope)
        revalidated = pstore.revalidate_all()
        return {"cleared": cleared, "revalidated": revalidated,
                "now": _template_summary(templates.template_for(scope))}

    return await _run(_go)


def _template(template_id: str) -> Dict[str, Any]:
    if template_id == "default":
        return templates.default_template()
    t = templates.find_template(int(template_id)) if template_id.isdigit() else None
    if t is None:
        raise LookupError(f"Template {template_id} not found.")
    return t


@router.post("/templates/preview")
async def preview_template(file: UploadFile = File(...)) -> Dict[str, Any]:
    data = await file.read(_TEMPLATE_PREVIEW_MAX + 1)
    if len(data) > _TEMPLATE_PREVIEW_MAX:
        raise HTTPException(status_code=413, detail="The file is larger than 10 MB.")
    try:
        parsed = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Not valid JSON: {exc}")
    stem = re.sub(r"\.json$", "", file.filename or "template", flags=re.I)
    suggested = re.sub(r"[_-]+", " ", stem).strip().title() or "Process template"
    if templates.looks_like_schema(parsed):
        schema, example, kind = parsed, templates.skeleton_from_schema(parsed, suggested), "schema"
    else:
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=422, detail="An example must be a JSON object.")
        schema, example, kind = templates.infer_schema(parsed, suggested), parsed, "inferred"
    return {"kind": kind, "schema": schema, "example": example, "problems": templates.check_schema(schema),
            "suggested_name": suggested}


@router.post("/templates", status_code=201)
async def create_template(body: TemplateCreate) -> Dict[str, Any]:
    def _go() -> Dict[str, Any]:
        if body.concept_id:
            _concept_or_404(body.concept_id)
        t = templates.create_template(body.name, body.schema_, body.example, body.kind, body.description,
                                      body.make_default, body.concept_id)
        if body.make_default:
            t["revalidated"] = pstore.revalidate_all()
        return t

    return await _run(_go)


@router.post("/templates/{template_id}/default")
async def make_default(template_id: int) -> Dict[str, Any]:
    def _go() -> Dict[str, Any]:
        t = templates.set_default(template_id)
        return {**t, "revalidated": pstore.revalidate_all()}

    return await _run(_go)


@router.get("/templates/{template_id}")
async def get_template(template_id: str) -> Dict[str, Any]:
    return await _run(_template, template_id)


@router.get("/templates/{template_id}/download")
async def download_template(template_id: str, kind: str = "schema") -> Response:
    return _download(await _run(_template, template_id), kind)


@router.delete("/templates/{template_id}")
async def delete_template(template_id: int) -> Dict[str, Any]:
    if not await _run(templates.delete_template, template_id):
        raise HTTPException(status_code=404, detail="Template not found.")
    return {"deleted": template_id}


# --------------------------------------------------------------------------- usage and resolution
@router.get("/usage")
async def usage(document_id: Optional[int] = None, concept_id: Optional[str] = None,
                subject_type: Optional[str] = None, subject_id: Optional[str] = None,
                limit: int = Query(500, ge=1, le=2000)) -> Dict[str, Any]:
    def _go() -> List[Dict[str, Any]]:
        ids = cstore.tree_descendants(concept_id) if concept_id else None
        return pstore.usage(document_id, ids, subject_type, subject_id, limit)

    rows = await _run(_go)
    return {"usage": rows, "count": len(rows)}


@router.get("/resolve")
async def resolve(goal: str = "") -> Dict[str, Any]:
    def _go() -> Dict[str, Any]:
        from app.catalog import match

        scope = match.scope_for_goal(goal)
        res = resolver.resolve(goal, scope)
        docs = [{k: d.get(k) for k in ("id", "concept_id", "title", "version", "status")}
                for d in res.get("documents") or []]
        return {"scope": scope, "mode": res.get("mode"), "message": res.get("message"),
                "candidates": res.get("candidates") or [], "documents": docs,
                "threshold": settings.PROCESS_MATCH_MIN_SCORE}

    return await _run(_go)
