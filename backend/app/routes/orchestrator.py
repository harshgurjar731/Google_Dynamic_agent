"""``POST /api/orchestrate`` and ``/orchestrate/stream``: design and create a new agent and
answer with it, or chat with an existing agent (``agent_id``) or conversation
(``conversation_id``). The design permission is checked here because the route policy
cannot see the request body; pipeline errors arrive as SSE ``error`` events."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.auth.context import current_principal
from app.dependencies import get_ai_client
from app.services import orchestrator_service

router = APIRouter(tags=["orchestrator"])


class ProcessKnowledgeRequest(BaseModel):
    enabled: bool = False
    document_ids: List[str] = []


class OrchestrateRequest(BaseModel):
    query: str
    agent_id: Optional[str] = None
    conversation_id: Optional[str] = None
    cleanup_agent: bool = False
    workflow: Optional[Any] = None  # accepted, not used here
    tier: Optional[str] = None
    image_base64: Optional[str] = None
    image_mime: Optional[str] = None
    attachments: Optional[List[Dict[str, Any]]] = None
    process_knowledge: Optional[ProcessKnowledgeRequest] = None


def _check_design_allowed(request: OrchestrateRequest) -> None:
    if request.agent_id or request.conversation_id:
        return
    p = current_principal()
    if p is None or p.can("orchestrator.use"):
        return
    raise HTTPException(status_code=403, detail={
        "message": f"Your role ({p.role_name or 'none'}) in {p.workspace_name or 'this workspace'} can chat with "
                   f"existing agents but not design new ones.",
        "code": "forbidden", "needs": ["orchestrator.use"]})


def _kwargs(request: OrchestrateRequest) -> Dict[str, Any]:
    return {"agent_id": request.agent_id, "conversation_id": request.conversation_id,
            "cleanup_agent": request.cleanup_agent, "tier": request.tier, "image_base64": request.image_base64,
            "image_mime": request.image_mime, "attachments": request.attachments,
            "process_knowledge": request.process_knowledge.model_dump() if request.process_knowledge else None}


@router.post("/orchestrate")
async def orchestrate(request: OrchestrateRequest, client: Any = Depends(get_ai_client)) -> Any:
    _check_design_allowed(request)
    return await orchestrator_service.orchestrate(client, request.query, **_kwargs(request))


@router.post("/orchestrate/stream")
async def orchestrate_stream(request: OrchestrateRequest, client: Any = Depends(get_ai_client)) -> StreamingResponse:
    _check_design_allowed(request)
    return StreamingResponse(orchestrator_service.orchestrate_stream(client, request.query, **_kwargs(request)),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
