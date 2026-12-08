"""Background runs: creation pipelines that outlive the request (workflow planning,
refinement and verification, agent design and evaluation, tool and activity synthesis
and rebuilds). Runs stream their events, can ask the user questions and wait for the
answers, and can be cancelled. Closing the event stream never stops a run.

A prerequisite answer never carries a credential value: the credential is stored in the
vault first and referred to by ``secret_id``. The stored run request leaves out the
base64 image (``has_image`` instead) to keep the runs table small."""
import asyncio
from functools import partial
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.dependencies import get_ai_client
from app.runs import runners
from app.runs.manager import manager

router = APIRouter(prefix="/runs", tags=["runs"])

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}


# --------------------------------------------------------------------------- models
class GuidanceRequest(BaseModel):
    mode: Literal["auto", "off", "selected"] = "auto"
    item_ids: List[int] = Field(default_factory=list)


class IndustryRequest(BaseModel):
    mode: Literal["auto", "off"] = "auto"


class ProcessKnowledgeRequest(BaseModel):
    enabled: bool = True
    document_ids: List[str] = Field(default_factory=list)
    guidance: Optional[GuidanceRequest] = None
    industry: Optional[IndustryRequest] = None


class WorkflowPlanRequest(BaseModel):
    goal: str = Field(min_length=1)
    process_knowledge: Optional[ProcessKnowledgeRequest] = None


class WorkflowRefineRequest(BaseModel):
    workflow_name: str = Field(min_length=1, max_length=200)
    instruction: str = Field(default="", max_length=4000)
    focus_step_ids: List[str] = Field(default_factory=list, max_length=50)
    origin: Literal["editor", "planner"] = "editor"
    execution_id: Optional[str] = None


class WorkflowVerifyRequest(BaseModel):
    workflow_name: str = Field(min_length=1, max_length=200)


class AgentEvaluateRequest(BaseModel):
    agent_id: str = Field(min_length=1)


class AgentRunRequest(BaseModel):
    query: str = Field(min_length=1)
    agent_id: Optional[str] = None
    conversation_id: Optional[str] = None
    tier: Optional[str] = None
    image_base64: Optional[str] = None
    image_mime: Optional[str] = None
    process_knowledge: Optional[ProcessKnowledgeRequest] = None


class Placement(BaseModel):
    definition: Dict[str, Any] = Field(default_factory=dict)
    after_step_id: Optional[str] = None
    before_step_ids: List[str] = Field(default_factory=list, max_length=20)


class SynthesisRequest(BaseModel):
    task: str = Field(min_length=1)
    purpose: Literal["tool", "activity"] = "tool"
    placement: Optional[Placement] = None


class RebuildRequest(BaseModel):
    tool_id: str = Field(min_length=1)
    error: str = Field(default="", max_length=8000)
    comment: str = Field(default="", max_length=4000)
    failing_input: Optional[Dict[str, Any]] = None
    expected_output: Any = None
    update_workflows: bool = True


class PrerequisiteAnswer(BaseModel):
    key: str
    action: Literal["vault", "text", "skip", "defer", "connector", "code", "database"]
    secret_id: Optional[str] = None
    connector_id: Optional[str] = None
    connection_id: Optional[str] = None
    text: Optional[str] = Field(default=None, max_length=2000)
    instruction: Optional[str] = Field(default=None, max_length=2000)


class DecisionAnswer(BaseModel):
    choice: str = Field(min_length=1)
    message: Optional[str] = Field(default=None, max_length=4000)
    answers: List[PrerequisiteAnswer] = Field(default_factory=list, max_length=50)


class ExtendRequest(BaseModel):
    seconds: int = Field(default=300, ge=30, le=3600)


def _pk(model: Optional[ProcessKnowledgeRequest]) -> Optional[Dict[str, Any]]:
    return model.model_dump(exclude_none=True) if model is not None else None


# --------------------------------------------------------------------------- starts
@router.post("/workflow-plan", status_code=202)
async def start_workflow_plan(body: WorkflowPlanRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    pk = _pk(body.process_knowledge)
    return await manager.start("workflow_plan", body.goal, body.model_dump(exclude_none=True),
                               partial(runners.workflow_plan, client=client, goal=body.goal, process_knowledge=pk))


@router.post("/workflow-refine", status_code=202)
async def start_workflow_refine(body: WorkflowRefineRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.services.workflow_engine.engine import get_workflow

    if await asyncio.to_thread(get_workflow, body.workflow_name) is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{body.workflow_name}' not found.")
    title = f"Refine {body.workflow_name}"
    return await manager.start("workflow_refine", title, body.model_dump(exclude_none=True),
                               partial(runners.workflow_refine, client=client, workflow_name=body.workflow_name,
                                       instruction=body.instruction, focus_step_ids=body.focus_step_ids or None,
                                       origin=body.origin, execution_id=body.execution_id))


@router.post("/workflow-verify", status_code=202)
async def start_workflow_verify(body: WorkflowVerifyRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    from app.services.workflow_engine.engine import get_workflow

    if await asyncio.to_thread(get_workflow, body.workflow_name) is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{body.workflow_name}' not found.")
    return await manager.start("workflow_verify", f"Verify {body.workflow_name}", body.model_dump(),
                               partial(runners.workflow_verify, client=client, workflow_name=body.workflow_name))


@router.post("/agent-evaluate", status_code=202)
async def start_agent_evaluate(body: AgentEvaluateRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    return await manager.start("agent_evaluate", f"Evaluate agent {body.agent_id}", body.model_dump(),
                               partial(runners.agent_evaluate, client=client, agent_id=body.agent_id))


@router.post("/agent", status_code=202)
async def start_agent(body: AgentRunRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    stored = body.model_dump(exclude_none=True, exclude={"image_base64"})
    stored["has_image"] = bool(body.image_base64)
    return await manager.start("agent", body.query, stored,
                               partial(runners.agent, client=client, query=body.query, agent_id=body.agent_id,
                                       conversation_id=body.conversation_id, tier=body.tier,
                                       image_base64=body.image_base64, image_mime=body.image_mime,
                                       process_knowledge=_pk(body.process_knowledge)))


@router.post("/synthesis", status_code=202)
async def start_synthesis(body: SynthesisRequest) -> Dict[str, Any]:
    placement = body.placement.model_dump(exclude_none=True) if body.placement else None
    return await manager.start(f"{body.purpose}_synthesis", body.task, body.model_dump(exclude_none=True),
                               partial(runners.synthesis, task=body.task, purpose=body.purpose, placement=placement))


@router.post("/rebuild", status_code=202)
async def start_rebuild(body: RebuildRequest) -> Dict[str, Any]:
    from app.services import code_rebuild
    from app.services.tool_resolver import tool_resolver

    record = await tool_resolver.get_tool(body.tool_id)
    if not record or record.get("error"):
        raise HTTPException(status_code=404, detail="Tool version not found.")
    try:
        code_rebuild.build_request(record, body.error, body.comment, body.failing_input, body.expected_output)
    except code_rebuild.RebuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    name = record.get("name") or str(body.tool_id)
    purpose = record.get("purpose") or "tool"
    title = f"Rebuild {name} (v{record.get('version')}) from a failure"
    request = {**body.model_dump(exclude_none=True), "mode": "rebuild", "name": name, "purpose": purpose}
    return await manager.start(f"{'activity' if purpose == 'activity' else 'tool'}_synthesis", title, request,
                               partial(runners.rebuild, tool_id=body.tool_id, name=name, purpose=purpose,
                                       error=body.error, comment=body.comment, failing_input=body.failing_input,
                                       expected_output=body.expected_output,
                                       update_workflows=body.update_workflows))


# --------------------------------------------------------------------------- reads
@router.get("")
async def list_runs(status: Optional[str] = None, kind: Optional[str] = None,
                    limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
    return {"runs": await manager.list_runs(status, kind, limit)}


@router.get("/{run_id}")
async def get_run(run_id: str) -> Dict[str, Any]:
    run = await manager.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    return run


@router.get("/{run_id}/events")
async def run_events(run_id: str, after: Optional[int] = None,
                     last_event_id: Optional[str] = Header(default=None)) -> StreamingResponse:
    if await manager.get(run_id) is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    start = after
    if start is None:
        try:
            start = int(last_event_id) if last_event_id else 0
        except ValueError:
            start = 0
    return StreamingResponse(manager.stream(run_id, start), media_type="text/event-stream", headers=_SSE_HEADERS)


@router.get("/{run_id}/report")
async def run_report(run_id: str) -> Dict[str, Any]:
    report = await manager.report(run_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    return report


# --------------------------------------------------------------------------- control
@router.post("/{run_id}/cancel")
async def cancel_run(run_id: str) -> Dict[str, Any]:
    if manager.cancel(run_id):
        return {"cancelled": True, "status": "cancelling"}
    run = await manager.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    return {"cancelled": False, "status": run.get("status")}


async def _run_known(run_id: str) -> bool:
    return manager.live(run_id) is not None or await manager.get(run_id) is not None


@router.post("/{run_id}/decisions/{decision_id}")
async def answer_decision(run_id: str, decision_id: str, body: DecisionAnswer) -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    if body.message:
        data["message"] = body.message
    if body.answers:
        data["answers"] = [a.model_dump(exclude_none=True) for a in body.answers]
    try:
        manager.answer(run_id, decision_id, body.choice, data or None)
    except (LookupError, ValueError) as exc:
        status = 409 if await _run_known(run_id) else 404
        raise HTTPException(status_code=status, detail=str(exc))
    return {"accepted": True, "choice": body.choice}


@router.post("/{run_id}/decisions/{decision_id}/extend")
async def extend_decision(run_id: str, decision_id: str, body: Optional[ExtendRequest] = None) -> Dict[str, Any]:
    seconds = body.seconds if body else 300
    try:
        result = manager.extend(run_id, decision_id, seconds)
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"deadline": result.get("deadline"), "timeout_s": result.get("timeout_s")}
