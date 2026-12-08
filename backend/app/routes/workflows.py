"""Workflow management and execution: SSE planning, create/read/update/delete with
validation, builder support (validation with rules, argument wiring, fan-out fixes,
script preview, the palette catalog), compiling and publishing to Temporal, archive and
delete, document inputs, prerequisites and execution. Execution starts a
Temporal-hosted run first and falls back to the local DAG engine.

Registry rows (``providers.temporal.registry``) are archived, never deleted, so run
history survives. Registry listings are read through ``services/remote_workflows.py``,
never only the first page. ``GENERATED_WORKFLOWS_DIR`` is resolved against the current
directory, so the backend runs from ``backend/``. ``main.py`` includes this router after
``routes/executions.py``. ``routes/remote_servers.py`` imports
``_check_required_inputs``, ``start_workflow_execution`` and ``worker_deployment``."""
import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.core.runtime import spawn
from app.dependencies import get_ai_client
from app.services import remote_workflows
from app.services.temporal_workflows_compiler import WorkflowCompileError, compile_workflow_to_python
from app.services.workflow_engine import engine
from app.services.workflow_engine.models import (
    BuilderCatalogResponse,
    CatalogAgent,
    CatalogConnector,
    CatalogDomain,
    CatalogTool,
    CreateWorkflowRequest,
    ExecuteWorkflowRequest,
    ScriptResponse,
    UpdateWorkflowRequest,
    ValidateWorkflowRequest,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStatus,
)
from app.services.workflow_engine.validation import format_errors, validate_workflow

logger = logging.getLogger(__name__)
router = APIRouter(tags=["workflows"])

REGISTRATION_POLL_SECONDS = 1.5
_ARCHIVE_DELAY_SECONDS = 5.0
_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}


class PlanRequest(BaseModel):
    goal: str = Field(min_length=1)
    process_knowledge: Optional[Dict[str, Any]] = None


class WireRequest(BaseModel):
    definition: Dict[str, Any]
    step_id: str


class FanOutRequest(BaseModel):
    definition: Dict[str, Any]


# --------------------------------------------------------------------------- helpers
def worker_deployment() -> str:
    """The caller's workspace task queue."""
    from app.auth import workers

    return workers.current_deployment_name()


def _ws() -> Optional[str]:
    from app.auth.context import current_workspace_id

    return current_workspace_id()


def _generated_dir() -> Path:
    path = Path(os.getcwd()) / settings.GENERATED_WORKFLOWS_DIR
    return path.resolve()


def _module_path(name: str) -> Path:
    return _generated_dir() / f"workflow_{name}.py"


def _write_module(name: str, code: str) -> Path:
    path = _module_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text(encoding="utf-8") != code:  # unchanged → no watcher restart
        path.write_text(code, encoding="utf-8")
    return path


def _remove_module(name: str) -> None:
    try:
        _module_path(name).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("could not remove the compiled module for %s: %s", name, exc)


def _registry_call(fn_name: str, *args: Any, **kwargs: Any) -> Optional[Dict[str, Any]]:
    """Registry reads and writes for the caller's workspace; None on failure."""
    from app.providers.temporal import registry

    try:
        return getattr(registry, fn_name)(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.info("workflow registry %s failed: %s", fn_name, exc)
        return None


def _find_remote_workflow(name: str) -> Optional[Dict[str, Any]]:
    return remote_workflows.find_remote_workflow(name, _ws())


def _get_registry_workflow_id(definition: Optional[WorkflowDefinition], name: str) -> Optional[str]:
    if definition is not None and definition.is_deployed and definition.id:
        return definition.id
    rec = _find_remote_workflow(name)
    return rec.get("id") if rec else None


def _workflow_or_404(name: str) -> WorkflowDefinition:
    wf = engine.get_workflow(name)
    if wf is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{name}' not found.")
    return wf


def _check_required_inputs(definition: WorkflowDefinition, payload: Dict[str, Any]) -> None:
    from app.workflow_inputs import run_input

    problems = run_input.check(definition, payload)
    if problems:
        raise HTTPException(status_code=422, detail={"message": "The run input is not valid.", "problems": problems})


async def _require_prerequisites(definition: WorkflowDefinition, client: Any) -> None:
    from app.services.workflow_engine.prerequisites import check_prerequisites

    result = await check_prerequisites(definition, client)
    if any(i.get("blocking") for i in result.get("items") or []):  # blocking means unmet
        raise HTTPException(status_code=409, detail={"message": "This workflow is not ready to run.",
                                                     "prerequisites": result})


def _trace_dispatch(name: str, execution_id: str, deployment: str, inputs: Dict[str, Any]) -> None:
    """Open the root span ``workflow <name>`` with ids forced from the execution id, so the worker's
    step spans join the same trace."""
    try:
        from app.observability import tracing

        attrs = {"gen_ai.workflow.name": name, "app.execution.id": execution_id, "app.execution.source": "temporal",
                 "app.deployment": deployment, "app.workflow.input": inputs}
        with tracing.span(f"workflow {name}", "workflow", attrs=attrs, root=True, link_current=True,
                          forced_ids=tracing.workflow_root_ids(execution_id)):
            pass
    except Exception as exc:  # noqa: BLE001 - tracing never fails a run
        logger.debug("dispatch span for %s failed: %s", execution_id, exc)


async def start_workflow_execution(name: str, inputs: Optional[Dict[str, Any]] = None,
                                   deployment: Optional[str] = None,
                                   execution_id: Optional[str] = None) -> Dict[str, Any]:
    from app.auth.context import current_principal
    from app.providers.temporal import executions as tex

    deployment = deployment or worker_deployment()
    p = current_principal()
    started = await tex.start(name, inputs or {}, execution_id=execution_id, task_queue=deployment,
                              workspace_id=_ws(), user_id=getattr(p, "id", None) if p and p.kind == "user" else None)
    eid = started.get("execution_id")
    if not eid:
        raise RuntimeError(f"Temporal did not start '{name}'.")
    _trace_dispatch(name, eid, deployment, inputs or {})
    return {"execution_id": eid, "workflow_name": name, "status": "RUNNING", "source": "temporal",
            "deployment_name": deployment}


async def _rule_validation(definition: WorkflowDefinition, client: Any, record: bool = False) -> Any:
    from app.services.workflow_engine.rule_validation import validate_with_rules

    return await validate_with_rules(definition, client, record=record)


# --------------------------------------------------------------------------- planning
@router.post("/workflows/plan")
async def plan(body: PlanRequest, client: Any = Depends(get_ai_client)) -> StreamingResponse:
    from app.services.workflow_planner import plan_workflow_stream

    return StreamingResponse(plan_workflow_stream(client, body.goal, body.process_knowledge),
                             media_type="text/event-stream", headers=_SSE_HEADERS)


# --------------------------------------------------------------------------- builder support (literal paths first)
@router.post("/workflows/validate")
async def validate(body: ValidateWorkflowRequest, client: Any = Depends(get_ai_client)) -> Any:
    return await _rule_validation(body.definition, client)


@router.post("/workflows/wire-arguments")
async def wire_arguments(body: WireRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.services.workflow_engine.argument_wiring import WiringError, wire_arguments as wire

    try:
        return await wire(body.definition, body.step_id, client=client)
    except WiringError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/workflows/fix-fan-outs")
def fix_fan_outs(body: FanOutRequest) -> Dict[str, Any]:
    from app.services.workflow_engine.builder_context import fix_fan_outs as fix

    definition, changes = fix(body.definition)
    return {"definition": definition, "changes": changes}


@router.post("/workflows/script/preview")
def script_preview(body: ValidateWorkflowRequest) -> ScriptResponse:
    try:
        code = compile_workflow_to_python(body.definition)
    except WorkflowCompileError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return ScriptResponse(workflow_name=body.definition.name, code=code, line_count=code.count("\n") + 1, stale=True)


@router.get("/workflows/builder/catalog")
async def builder_catalog(client: Any = Depends(get_ai_client)) -> BuilderCatalogResponse:
    from app.catalog import store as cstore
    from app.catalog.vocab import AGENT_TIERS
    from app.routes.settings import model_label
    from app.services import agent_service, connector_service, tool_registry
    from app.services.tool_resolver import tool_resolver

    async def _agents() -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for page in range(20):
            batch = (await agent_service.list_agents(client, page, 100)).get("items") or []
            out.extend(batch)
            if len(batch) < 100:
                break
        return out

    agents_raw, dynamic, connectors_raw = await asyncio.gather(
        _agents(), tool_resolver.list_tools(), connector_service.list_connectors(), return_exceptions=True)
    agents_raw = agents_raw if isinstance(agents_raw, list) else []
    dynamic = dynamic if isinstance(dynamic, list) else []
    connectors_raw = (connectors_raw.get("items") or []) if isinstance(connectors_raw, dict) else []

    ids = [str(a.get("id")) for a in agents_raw if a.get("id")]
    ann = await asyncio.to_thread(cstore.annotations_for_many, "agent", ids) if ids else {}
    tiers = await asyncio.to_thread(cstore.tiers_for_agents, ids) if ids else {}
    agents: List[CatalogAgent] = []
    domain_counts: Dict[str, int] = {}
    for a in agents_raw:
        aid = str(a.get("id"))
        att = agent_service._attachments_of(a)
        domains = list((ann.get(aid) or {}).get("serves_domain") or [])
        for d in domains:
            domain_counts[d] = domain_counts.get(d, 0) + 1
        agents.append(CatalogAgent(id=aid, name=a.get("name") or aid, model=a.get("model"),
                                   description=a.get("description") or "", tier=tiers.get(aid),
                                   tools=list(att.get("tools") or []), connectors=list(att.get("connectors") or []),
                                   domains=domains))

    tools: List[CatalogTool] = [CatalogTool(name=name, description=f"Built-in capability: {spec.get('type') or name}",
                                            source="builtin")
                                for name, spec in tool_registry.BUILTIN_TOOLS.items()]
    for name, spec in tool_registry.ALL_TOOLS.items():
        fn = spec.get("function") if isinstance(spec, dict) else None
        if not fn:
            continue
        params = fn.get("parameters") or {}
        tools.append(CatalogTool(name=name, description=fn.get("description") or "",
                                 parameters=params.get("properties") or {}, required=list(params.get("required") or []),
                                 status="approved", source="native"))
    activities: List[CatalogTool] = []
    for t in dynamic:
        if (t.get("status") or "").lower() not in ("approved", "active"):
            continue
        schema = t.get("schema_json") or t.get("parameters") or {}
        if isinstance(schema, dict) and "properties" in schema:
            props, req = schema.get("properties") or {}, list(schema.get("required") or [])
        else:
            props, req = (schema if isinstance(schema, dict) else {}), []
        item = CatalogTool(name=t.get("name") or "", description=t.get("description") or "", parameters=props,
                           required=req, status=t.get("status"), source="dynamic")
        (activities if t.get("purpose") == "activity" else tools).append(item)

    connectors = [CatalogConnector(id=str(c.get("id")), name=c.get("name") or str(c.get("id")),
                                   description=c.get("description") or "", icon_url=c.get("icon_url"),
                                   is_directory=bool(c.get("is_directory")),
                                   is_authenticated=bool(c.get("is_authenticated")),
                                   active=c.get("active", True) is not False)
                  for c in connectors_raw]
    domains: List[CatalogDomain] = []
    for did, count in sorted(domain_counts.items()):
        c = await asyncio.to_thread(cstore.get_concept, did)
        if c:
            domains.append(CatalogDomain(id=did, label=c["label"], parent_id=c.get("parent_id"), agent_count=count))
    models = [{"id": m, "label": model_label(m), "default": m == settings.DEFAULT_AGENT_MODEL}
              for m in settings.agent_model_choices]
    return BuilderCatalogResponse(agents=agents, tools=tools, activities=activities, connectors=connectors,
                                  domains=domains, models=models, tiers=list(AGENT_TIERS))


# --------------------------------------------------------------------------- create / list / read
@router.post("/workflows", status_code=201)
async def create_workflow(body: CreateWorkflowRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.services import agent_service

    definition = body.definition
    if await asyncio.to_thread(engine.get_workflow, definition.name) is not None:
        raise HTTPException(status_code=409, detail=f"Workflow '{definition.name}' already exists. "
                                                    f"Use PUT to update it.")
    result = validate_workflow(definition)
    if not result.valid:
        raise HTTPException(status_code=422, detail=f"Workflow definition is invalid: {format_errors(result)}")
    definition.published_hash = None
    definition.is_deployed = False
    await asyncio.to_thread(engine.save_workflow, definition)
    await asyncio.to_thread(engine.forget_deleted_workflow, definition.name)
    step_text = "\n".join(f"{s.id}: {getattr(s, 'description', '') or ''}" for s in definition.steps)[:2000]
    agent_service.schedule_classification(client, "workflow", definition.name, definition.name,
                                          definition.description, step_text)
    return {"workflow_name": definition.name, "message": f"Workflow '{definition.name}' saved as a draft.",
            "steps": len(definition.steps),
            "warnings": [i.model_dump() for i in result.issues if i.severity == "warning"]}


@router.get("/workflows")
async def list_workflows(include_archived: bool = True) -> Dict[str, Any]:
    local = await asyncio.to_thread(engine.list_workflows)
    deleted = set(await asyncio.to_thread(engine.deleted_workflow_names))
    try:
        remote = await asyncio.to_thread(remote_workflows.list_remote_workflows, _ws())
    except Exception as exc:  # noqa: BLE001
        logger.info("registry listing failed: %s", exc)
        remote = []
    by_name = {r.get("name"): r for r in remote if r.get("name")}
    rows: List[Dict[str, Any]] = []
    for wf in local:
        r = by_name.pop(wf.name, None)
        d = wf.model_dump(mode="json")
        d["archived"] = bool(wf.archived or (r or {}).get("archived"))
        d["remote_id"] = (r or {}).get("id")
        d["registered"] = r is not None
        rows.append(d)
    for name, r in by_name.items():
        if name in deleted:
            continue
        rows.append({"name": name, "id": r.get("id"), "description": r.get("description") or "", "steps": [],
                     "archived": bool(r.get("archived")), "is_deployed": True, "remote_only": True,
                     "registered": True, "remote_id": r.get("id")})
    if not include_archived:
        rows = [r for r in rows if not r.get("archived")]
    return {"workflows": rows, "count": len(rows)}


@router.get("/workflows/{name}")
async def get_workflow(name: str) -> Dict[str, Any]:
    wf = await asyncio.to_thread(engine.get_workflow, name)
    remote = await asyncio.to_thread(_find_remote_workflow, name)
    if wf is None and remote is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{name}' not found.")
    if wf is None:
        return {"name": name, "id": remote.get("id"), "description": remote.get("description") or "", "steps": [],
                "archived": bool(remote.get("archived")), "remote_only": True, "remote": remote}
    d = wf.model_dump(mode="json")
    d["archived"] = bool(wf.archived or (remote or {}).get("archived"))
    d["remote"] = remote
    return d


# --------------------------------------------------------------------------- update
@router.put("/workflows/{name}")
async def update_workflow(name: str, body: UpdateWorkflowRequest) -> Dict[str, Any]:
    from app.services.workflow_revision_service import record_external_change

    existing = await asyncio.to_thread(_workflow_or_404, name)
    definition = body.definition
    if definition.name != name:
        raise HTTPException(status_code=400, detail="A workflow cannot be renamed: its name is part of the compiled "
                                                    "module and the registry.")
    result = validate_workflow(definition)
    if not result.valid:
        raise HTTPException(status_code=422, detail=f"Workflow definition is invalid: {format_errors(result)}")
    definition.id = existing.id
    definition.is_deployed = existing.is_deployed
    definition.archived = existing.archived
    definition.published_hash = existing.published_hash
    if existing.is_deployed and not existing.published_hash:
        definition.published_hash = existing.semantic_hash()
    await asyncio.to_thread(engine.save_workflow, definition)
    await asyncio.to_thread(record_external_change, name, existing, definition, "builder",
                            "Edited in the visual builder")
    return {"workflow_name": name, "message": f"Workflow '{name}' saved.",
            "has_unpublished_changes": definition.has_unpublished_changes,
            "warnings": [i.model_dump() for i in result.issues if i.severity == "warning"]}


@router.post("/workflows/{name}/steps/{step_id}/rebuild-activity")
async def rebuild_activity(name: str, step_id: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.services.workflow_engine.activity_rebuild import RebuildError, rebuild_step_activity

    wf = await asyncio.to_thread(_workflow_or_404, name)
    try:
        resolution, changed = await rebuild_step_activity(wf, step_id)
    except RebuildError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if changed:
        await asyncio.to_thread(engine.save_workflow, wf)
    validation = await _rule_validation(wf, client)
    return {"status": resolution.status, "tool": resolution.name, "tool_id": resolution.tool_id,
            "version": resolution.version, "issues": list(resolution.issues or []),
            "message": resolution.message or resolution.reason,
            "rolled_back": resolution.status in ("failed", "blocked"), "changed": changed,
            "validation": validation}


# --------------------------------------------------------------------------- compile, register, publish
@router.get("/workflows/{name}/script")
async def get_script(name: str) -> ScriptResponse:
    wf = await asyncio.to_thread(_workflow_or_404, name)
    try:
        code = compile_workflow_to_python(wf)
    except WorkflowCompileError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    path = _module_path(name)
    on_disk = path.read_text(encoding="utf-8") if path.exists() else None
    return ScriptResponse(workflow_name=name, code=code, line_count=code.count("\n") + 1, stale=on_disk != code)


async def register_workflow(name: str, wait_seconds: Optional[float] = None) -> Dict[str, Any]:
    from app.providers.temporal import registry

    wf = await asyncio.to_thread(_workflow_or_404, name)
    try:
        code = compile_workflow_to_python(wf)
    except WorkflowCompileError as exc:
        raise HTTPException(status_code=422, detail=f"The workflow could not be compiled: {exc}")
    since = time.time()
    path = await asyncio.to_thread(_write_module, name, code)
    deployment = worker_deployment()
    out: Dict[str, Any] = {"workflow_name": name, "file_path": str(path), "worker_deployment": deployment}
    import hashlib

    module_sha = hashlib.sha256(code.encode("utf-8")).hexdigest()
    existing = await asyncio.to_thread(_find_remote_workflow, name)
    rec = await asyncio.to_thread(_registry_call, "register", _ws(), name, None, wf.description, deployment,
                                  module_sha)
    if rec is None and existing is None:
        out.update(server_action="error", message="The workflow registry could not be written.")
        return out
    remote_id = (rec or existing or {}).get("id")
    out["remote_id"] = remote_id
    if existing is not None:
        out.update(server_action="updated", message=f"Workflow '{name}' updated.")
        if not settings.WORKFLOW_WORKER_ENABLED:
            out.update(server_action="pending_worker",
                       detail="The workflow worker is disabled (WORKFLOW_WORKER_ENABLED=false); runs will wait until "
                              "a worker polls the task queue.")
    else:
        wait = float(settings.WORKFLOW_REGISTRATION_WAIT if wait_seconds is None else wait_seconds)
        polled = False
        if settings.WORKFLOW_WORKER_ENABLED and wait > 0:
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                try:
                    if await registry.wait_for_poller(deployment, since=since,
                                                      timeout=min(REGISTRATION_POLL_SECONDS,
                                                                  max(0.1, deadline - time.monotonic()))):
                        polled = True
                        break
                except Exception as exc:  # noqa: BLE001
                    logger.info("poller check for %s failed: %s", deployment, exc)
                    await asyncio.sleep(REGISTRATION_POLL_SECONDS)
        if polled:
            out.update(server_action="registered", message=f"Workflow '{name}' registered with the worker.")
        else:
            out.update(server_action="pending_worker", message=f"Workflow '{name}' is published; it becomes "
                                                              f"runnable once a worker polls '{deployment}'.")
            if not settings.WORKFLOW_WORKER_ENABLED:
                out["detail"] = "The workflow worker is disabled (WORKFLOW_WORKER_ENABLED=false)."
    wf.published_hash = wf.semantic_hash()  # the module on disk is what runs
    wf.is_deployed = True
    if remote_id and not wf.id:
        wf.id = remote_id
    await asyncio.to_thread(engine.save_workflow, wf)
    return out


@router.post("/workflows/{name}/register")
async def register(name: str, wait_seconds: Optional[float] = Query(default=None, ge=0, le=300)) -> Dict[str, Any]:
    return await register_workflow(name, wait_seconds)


@router.post("/workflows/{name}/publish")
async def publish(name: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    wf = await asyncio.to_thread(_workflow_or_404, name)
    validation = await _rule_validation(wf, client, record=True)
    if not getattr(validation, "valid", True):
        raise HTTPException(status_code=422, detail={"message": "The workflow is not valid.",
                                                     "validation": validation.model_dump()})
    result = await register_workflow(name)
    if result.get("server_action") == "error":
        raise HTTPException(status_code=502, detail=result.get("message") or "Publishing failed.")
    saved = await asyncio.to_thread(engine.get_workflow, name)
    return {**result, "registration_pending": result.get("server_action") == "pending_worker",
            "published_hash": saved.published_hash if saved else None, "has_unpublished_changes": False}


@router.post("/workflows/{name}/export")
async def export(name: str) -> Dict[str, Any]:
    result = await register_workflow(name)
    path = _module_path(name)
    return {**result, "code": path.read_text(encoding="utf-8") if path.exists() else ""}


# --------------------------------------------------------------------------- archive / delete
async def _archive_remote_later(name: str, workflow_id: Optional[str]) -> None:
    await asyncio.sleep(_ARCHIVE_DELAY_SECONDS)
    wid = workflow_id or (await asyncio.to_thread(_find_remote_workflow, name) or {}).get("id")
    if wid:
        await asyncio.to_thread(_registry_call, "archive", wid)


@router.put("/workflows/{name}/archive")
async def archive(name: str) -> Dict[str, Any]:
    wf = await asyncio.to_thread(_workflow_or_404, name)
    wid = await asyncio.to_thread(_get_registry_workflow_id, wf, name)
    wf.archived = True
    await asyncio.to_thread(engine.save_workflow, wf)
    await asyncio.to_thread(_remove_module, name)
    spawn(_archive_remote_later(name, wid), name=f"archive:{name}")
    return {"workflow_name": name, "archived": True}


@router.put("/workflows/{name}/unarchive")
async def unarchive(name: str) -> Dict[str, Any]:
    wf = await asyncio.to_thread(_workflow_or_404, name)
    wid = await asyncio.to_thread(_get_registry_workflow_id, wf, name)
    if wid:
        await asyncio.to_thread(_registry_call, "unarchive", wid)
    wf.archived = False
    await asyncio.to_thread(engine.save_workflow, wf)
    if wf.is_deployed:
        try:
            await asyncio.to_thread(_write_module, name, compile_workflow_to_python(wf))
        except WorkflowCompileError as exc:
            return {"workflow_name": name, "archived": False, "warning": f"Not recompiled: {exc}"}
    return {"workflow_name": name, "archived": False}


@router.delete("/workflows/{name}")
async def delete_workflow(name: str) -> Dict[str, Any]:
    from app.services import delete_rules
    from app.workflow_inputs import documents
    from app.workflow_revisions.store import forget_workflow as forget_revisions

    wf = await asyncio.to_thread(engine.get_workflow, name)
    wid = await asyncio.to_thread(_get_registry_workflow_id, wf, name)
    if wf is None and wid is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{name}' not found.")
    await asyncio.to_thread(engine.delete_workflow, name)  # also remembers the name
    try:
        await asyncio.to_thread(forget_revisions, name)
    except Exception as exc:  # noqa: BLE001
        logger.info("revision history for %s not removed: %s", name, exc)
    await asyncio.to_thread(_remove_module, name)
    if wid:
        await asyncio.to_thread(_registry_call, "archive", wid)  # never deleted: keeps run history
    try:
        await documents.forget_workflow(name)
    except Exception as exc:  # noqa: BLE001
        logger.info("input libraries for %s not forgotten: %s", name, exc)
    await asyncio.to_thread(delete_rules.forget_in_graph, "workflow", name)
    return {"deleted": name, "registry_archived": bool(wid)}


# --------------------------------------------------------------------------- document inputs
@router.post("/workflows/{name}/inputs/{field}/documents", status_code=201)
async def upload_input_document(name: str, field: str, file: UploadFile = File(...)) -> Dict[str, Any]:
    from app.workflow_inputs import documents

    wf = await asyncio.to_thread(_workflow_or_404, name)
    content = await file.read()
    try:
        return await documents.upload(wf, field, file.filename or "document", content, file.content_type)
    except documents.DocumentInputError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.delete("/workflows/{name}/inputs/{field}/documents/{document_id}")
async def remove_input_document(name: str, field: str, document_id: str) -> Dict[str, Any]:
    from app.workflow_inputs import documents

    wf = await asyncio.to_thread(_workflow_or_404, name)
    try:
        return await documents.remove_upload(wf, field, document_id)
    except documents.DocumentInputError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/workflows/{name}/prerequisites")
async def prerequisites(name: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.services.workflow_engine.prerequisites import check_prerequisites

    wf = await asyncio.to_thread(_workflow_or_404, name)
    return await check_prerequisites(wf, client)


# --------------------------------------------------------------------------- execute
@router.post("/workflows/{name}/execute")
async def execute(name: str, body: ExecuteWorkflowRequest, client: Any = Depends(get_ai_client)) -> Any:
    wf = await asyncio.to_thread(engine.get_workflow, name)
    if wf is not None:
        _check_required_inputs(wf, body.input)
        await _require_prerequisites(wf, client)
    try:
        return await start_workflow_execution(name, body.input, worker_deployment(), body.execution_id)
    except Exception as exc:  # noqa: BLE001 - fall back to the local engine
        if wf is None:
            raise HTTPException(status_code=404, detail=f"Workflow '{name}' not found ({exc}).")
        logger.info("Temporal start of %s failed (%s); running on the local engine", name, exc)
    import uuid
    from datetime import datetime, timezone

    eid = body.execution_id or f"local-{uuid.uuid4()}"
    stub = WorkflowRun(execution_id=eid, workflow_name=name, status=WorkflowStatus.RUNNING,
                       start_time=datetime.now(timezone.utc), variables=dict(body.input))
    engine._execution_store[eid] = stub

    async def _run() -> None:
        try:
            await engine.execute_workflow(name, body.input, eid)
        except Exception as exc:  # noqa: BLE001
            run = engine._execution_store.get(eid) or stub
            run.status = WorkflowStatus.FAILED
            run.result = {"error": str(exc)}
            run.end_time = datetime.now(timezone.utc)

    spawn(_run(), name=f"local-run:{eid}")
    return JSONResponse({"execution_id": eid, "workflow_name": name, "status": "RUNNING", "source": "local",
                         "start_time": stub.start_time.isoformat()})


@router.get("/workflows/{name}/executions")
async def workflow_executions(name: str, status: Optional[str] = None, search: Optional[str] = None,
                              page_size: int = Query(50, ge=1, le=200),
                              next_page_token: Optional[str] = None) -> Dict[str, Any]:
    from app.services.workflow_engine import executions

    return await executions.list_runs(name, status, search, None, page_size, next_page_token)
