"""Create, read, update and delete agents (the agent registry), with connector
attachments, guardrail configuration, optional rules and knowledge-graph opt-in.
Sorting reads every page (up to 2,000 agents), because sorting one page would not make
page 2 continue page 1. Deleting removes only the agent — its tools, libraries and
connectors are detached, not deleted."""
import asyncio
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.config import settings
from app.dependencies import get_ai_client
from app.services import agent_service, delete_rules

router = APIRouter(prefix="/agents", tags=["agents"])

_SORTS = ("newest", "oldest", "name_asc", "name_desc")
_Score = Optional[float]


class ConnectorRef(BaseModel):
    connector_id: str
    include: Optional[List[str]] = None
    exclude: Optional[List[str]] = None
    requires_confirmation: Optional[List[str]] = None


class GuardrailCategoryThresholdsRequest(BaseModel):
    """The union of the v1 and v2 moderation categories (``core/specs.V1_CATEGORIES``/``V2_CATEGORIES``)."""
    sexual: _Score = Field(default=None, ge=0, le=1)
    hate_and_discrimination: _Score = Field(default=None, ge=0, le=1)
    violence_and_threats: _Score = Field(default=None, ge=0, le=1)
    dangerous_and_criminal_content: _Score = Field(default=None, ge=0, le=1)
    dangerous: _Score = Field(default=None, ge=0, le=1)
    criminal: _Score = Field(default=None, ge=0, le=1)
    selfharm: _Score = Field(default=None, ge=0, le=1)
    health: _Score = Field(default=None, ge=0, le=1)
    financial: _Score = Field(default=None, ge=0, le=1)
    law: _Score = Field(default=None, ge=0, le=1)
    pii: _Score = Field(default=None, ge=0, le=1)
    jailbreaking: _Score = Field(default=None, ge=0, le=1)


class ModerationConfigRequest(BaseModel):
    model_name: Optional[str] = None
    custom_category_thresholds: Optional[GuardrailCategoryThresholdsRequest] = None
    ignore_other_categories: bool = False
    action: Literal["block", "none"] = "block"


class GuardrailConfigRequest(BaseModel):
    block_on_error: bool = True
    moderation_llm_v1: Optional[ModerationConfigRequest] = None
    moderation_llm_v2: Optional[ModerationConfigRequest] = None


class AgentRuleRef(BaseModel):
    rule_id: str
    source: Literal["ai", "user"] = "user"
    reason: str = ""


class CreateAgentRequest(BaseModel):
    name: str
    model: str = Field(default_factory=lambda: settings.DEFAULT_AGENT_MODEL)
    instructions: str = "You are a helpful assistant."
    description: Optional[str] = None
    tier: Optional[str] = None
    tools: List[Any] = Field(default_factory=list)
    document_library_ids: List[str] = Field(default_factory=list)
    connectors: List[ConnectorRef] = Field(default_factory=list)
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    random_seed: Optional[int] = None
    frequency_penalty: Optional[float] = None
    presence_penalty: Optional[float] = None
    knowledge_graph: bool = False
    guardrails: Optional[List[GuardrailConfigRequest]] = None
    rules: Optional[List[AgentRuleRef]] = None


class UpdateAgentRequest(BaseModel):
    name: Optional[str] = None
    model: Optional[str] = None
    instructions: Optional[str] = None
    description: Optional[str] = None
    tier: Optional[str] = None
    tools: Optional[List[Any]] = None
    document_library_ids: Optional[List[str]] = None
    connectors: Optional[List[ConnectorRef]] = None
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    random_seed: Optional[int] = None
    frequency_penalty: Optional[float] = None
    presence_penalty: Optional[float] = None
    knowledge_graph: Optional[bool] = None
    guardrails: Optional[List[GuardrailConfigRequest]] = None
    rules: Optional[List[AgentRuleRef]] = None


async def _sorted_page(client: Any, page: int, page_size: int, sort: str) -> Dict[str, Any]:
    everything: List[Dict[str, Any]] = []
    for p in range(20):
        res = await agent_service.list_agents(client, p, 100)
        batch = res.get("items") or []
        everything.extend(batch)
        if len(batch) < 100:
            break
    if sort in ("newest", "oldest"):
        everything.sort(key=lambda a: str(a.get("created_at") or ""), reverse=sort == "newest")
    else:
        everything.sort(key=lambda a: str(a.get("name") or "").lower(), reverse=sort == "name_desc")
    start = page * page_size
    total_pages = max(1, -(-len(everything) // page_size))
    return {"items": everything[start:start + page_size], "page": page, "page_size": page_size,
            "total_pages": total_pages, "count": len(everything)}


@router.get("")
async def list_agents(page: int = 0, page_size: int = 20, sort: Optional[str] = None,
                      client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    page, page_size = max(0, page), max(1, min(page_size, 100))
    if sort in _SORTS:
        return await _sorted_page(client, page, page_size, sort)
    return await agent_service.list_agents(client, page, page_size)


@router.get("/{agent_id}")
async def get_agent(agent_id: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    return await agent_service.get_agent(client, agent_id)


@router.post("")
async def create_agent(body: CreateAgentRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    return await agent_service.create_agent(client, body.model_dump(exclude_none=True))


@router.patch("/{agent_id}")
async def update_agent(agent_id: str, body: UpdateAgentRequest, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    return await agent_service.update_agent(client, agent_id, body.model_dump(exclude_none=True))


@router.delete("/{agent_id}")
async def delete_agent(agent_id: str, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    result = await agent_service.delete_agent(client, agent_id)
    graph = await asyncio.to_thread(delete_rules.forget_in_graph, "agent", agent_id)
    try:
        from app.rag import scope

        scope.invalidate(agent_id)
    except Exception:  # noqa: BLE001
        pass
    return {**(result or {}), "graph": graph}
