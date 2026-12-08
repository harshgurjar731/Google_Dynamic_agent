"""The Rules page API: the rule-type catalog, rules and categories, restoring recommended
rules, per-agent selections (applied to the live agent), workflow rule views, the event
log, and an LLM suggestion of which optional rules fit. Fix-type rules are applied to
the live agent; block-type rules are only reported — silently changing a person's model
choice would be worse than telling them. ``/rules/categories`` is registered before
``/rules/{rule_id}`` so "categories" is never read as a rule id."""
import asyncio
import logging
from typing import Any, Callable, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.dependencies import get_ai_client
from app.rules import catalog, runtime, seed, select, store
from app.rules.store import RuleError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/rules", tags=["rules"])


class RuleCreate(BaseModel):
    type: str
    name: str = ""
    description: str = ""
    params: Dict[str, Any] = Field(default_factory=dict)
    enforcement: Optional[str] = None
    always_on: bool = False
    enabled: bool = True
    category: Optional[str] = None
    targets: Optional[List[str]] = None


class RuleUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    params: Optional[Dict[str, Any]] = None
    enforcement: Optional[str] = None
    always_on: Optional[bool] = None
    enabled: Optional[bool] = None
    category: Optional[str] = None
    targets: Optional[List[str]] = None


class CategoryCreate(BaseModel):
    name: str
    description: str = ""
    color: str = "slate"
    icon: str = "Tag"
    scope: Literal["agent", "workflow", "both"] = "both"
    rule_types: List[str] = Field(default_factory=list)
    default_enforcement: Optional[str] = None
    default_applies: Optional[str] = None


class CategoryUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = None
    icon: Optional[str] = None
    scope: Optional[Literal["agent", "workflow", "both"]] = None
    rule_types: Optional[List[str]] = None
    default_enforcement: Optional[str] = None  # "" clears it
    default_applies: Optional[str] = None  # "" clears it


class AgentRuleItem(BaseModel):
    rule_id: str
    source: Literal["ai", "user"] = "user"
    reason: str = ""


class AgentRulesBody(BaseModel):
    rules: List[AgentRuleItem] = Field(default_factory=list)


class SuggestBody(BaseModel):
    scope: str = "agent"
    name: Optional[str] = None
    description: Optional[str] = None
    instructions: Optional[str] = None
    tier: Optional[str] = None
    model: Optional[str] = None
    tools: List[Any] = Field(default_factory=list)
    connectors: List[Any] = Field(default_factory=list)
    definition: Optional[Dict[str, Any]] = None


async def _guard(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except RuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/types")
async def rule_types(scope: Optional[str] = None) -> Dict[str, Any]:
    types = catalog.types_for(scope) if scope else [t for s in ("agent", "workflow") for t in catalog.types_for(s)]
    return {"types": [t.to_dict() for t in types], "checkpoints": catalog.CHECKPOINTS}


def _rules_with_usage(scope: Optional[str]) -> Dict[str, Any]:
    usage = store.rule_usage()
    rows = [{**r, "usage": {"agents": int((usage.get(r["id"]) or {}).get("agents", 0))}}
            for r in store.list_rules(scope)]
    return {"rules": rows, "count": len(rows)}


@router.get("")
async def list_rules(scope: Optional[str] = None) -> Dict[str, Any]:
    return await _guard(_rules_with_usage, scope)


@router.post("", status_code=201)
async def create_rule(body: RuleCreate) -> Dict[str, Any]:
    return await _guard(store.create_rule, body.type, body.name, body.description, body.params, body.enforcement,
                        body.always_on, body.enabled, category=body.category, targets=body.targets)


# ---- categories (before /{rule_id})
@router.get("/categories")
async def list_categories() -> Dict[str, Any]:
    rows = await _guard(store.list_categories)
    return {"categories": rows, "count": len(rows)}


@router.post("/categories", status_code=201)
async def create_category(body: CategoryCreate) -> Dict[str, Any]:
    data = body.model_dump()
    return await _guard(store.create_category, data.pop("name"), data.pop("description"), data.pop("color"),
                        data.pop("icon"), **data)


@router.patch("/categories/{category_id}")
async def update_category(category_id: str, body: CategoryUpdate) -> Dict[str, Any]:
    return await _guard(store.update_category, category_id, body.model_dump(exclude_unset=True))


@router.delete("/categories/{category_id}")
async def delete_category(category_id: str) -> Dict[str, Any]:
    if not await _guard(store.delete_category, category_id):
        raise HTTPException(status_code=404, detail="Category not found.")
    return {"deleted": category_id}


# ---- agents
@router.get("/agents/{agent_id}")
async def agent_rules(agent_id: str) -> Dict[str, Any]:
    entries = await _guard(store.agent_rule_entries, agent_id)
    return {"rules": entries, "selectable": await _guard(store.selectable_rules, "agent")}


def _plain(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}) or {})


async def _apply_to_agent(client: Any, agent_id: str, selection: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    from app.rules import apply
    from app.services import agent_service

    agent = await agent_service.get_agent(client, agent_id)
    tools = list(agent.get("tools") or [])
    tool_keys = [t.get("name") or (t.get("function") or {}).get("name") if isinstance(t, dict) else t for t in tools]
    connectors = list(agent.get("connectors") or [])
    connector_ids = [c.get("connector_id") or c.get("id") if isinstance(c, dict) else c for c in connectors]
    guardrails = agent.get("guardrails")
    guard_dict = guardrails[0] if isinstance(guardrails, list) and guardrails else (guardrails or None)
    prepared = await asyncio.to_thread(apply.prepare_agent, agent.get("model"), agent.get("instructions") or "",
                                       [k for k in tool_keys if k], [c for c in connector_ids if c], guard_dict,
                                       selection, "manual", agent_id)
    patch: Dict[str, Any] = {}
    kept = set(prepared.tool_keys)
    if len(kept) != len([k for k in tool_keys if k]):
        patch["tools"] = [t for t, k in zip(tools, tool_keys) if k in kept]
    filtered = prepared.filter_connector_refs(connectors)
    if len(filtered) != len(connectors):
        patch["connectors"] = filtered
    if prepared.guardrails != guard_dict and prepared.guardrails is not None:
        patch["guardrails"] = [prepared.guardrails]
    if patch:
        await agent_service.update_agent(client, agent_id, patch, skip_rules=True)
    runtime.record(prepared.outcomes, scope="agent", subject_id=agent_id)
    return prepared.outcomes


@router.put("/agents/{agent_id}")
async def set_agent_rules(agent_id: str, body: AgentRulesBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    selection = [r.model_dump() for r in body.rules]
    await _guard(store.set_agent_rules, agent_id, selection)
    outcomes: List[Dict[str, Any]] = []
    try:
        outcomes = await _apply_to_agent(client, agent_id, selection)
    except Exception as exc:  # noqa: BLE001 - the selection stays saved
        logger.warning("Rules saved for agent %s but not applied to the live agent: %s", agent_id, exc)
    return {"rules": await _guard(store.agent_rule_entries, agent_id), "outcomes": runtime.summarise(outcomes)}


@router.get("/agents/{agent_id}/activity")
async def agent_activity(agent_id: str) -> Dict[str, Any]:
    activity = await _guard(store.agent_activity, agent_id)
    blocks = await _guard(store.list_events, "agent", agent_id, None, "blocked", False, 50)
    return {"activity": activity, "recent_blocks": blocks}


# ---- workflows
def _workflow_rules(name: str) -> Dict[str, Any]:
    from app.services.workflow_engine import engine

    workflow = engine.get_workflow(name)
    if workflow is None:
        raise LookupError(f"Workflow '{name}' not found")
    refs = {r.rule_id: r for r in workflow.rules or []}
    rows = []
    for r in store.effective_rules("workflow", list(refs), subject_id=name):
        if r["always_on"]:
            applied_by, reason = "always", ""
        elif name in r["targets"]:
            applied_by, reason = "targeted", ""
        else:
            ref = refs.get(r["id"])
            applied_by, reason = (ref.source if ref else "user"), (ref.reason if ref else "") or ""
        rows.append({**r, "applied_by": applied_by, "reason": reason})
    events = store.list_events("workflow", name, None, None, False, 100)
    return {"rules": rows, "events": events}


@router.get("/workflows/{name}")
async def workflow_rules(name: str) -> Dict[str, Any]:
    try:
        return await _guard(_workflow_rules, name)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ---- events and suggestions
@router.get("/events")
async def events(scope: Optional[str] = None, subject_id: Optional[str] = None, rule_id: Optional[str] = None,
                 outcome: Optional[str] = None, include_passed: bool = False, limit: int = 100) -> Dict[str, Any]:
    rows = await _guard(store.list_events, scope, subject_id, rule_id, outcome, include_passed, max(1, min(limit, 1000)))
    return {"events": rows, "count": len(rows)}


@router.post("/suggest")
async def suggest(body: SuggestBody, client: Any = Depends(get_ai_client)) -> Dict[str, Any]:
    if body.scope not in ("agent", "workflow"):
        raise HTTPException(status_code=400, detail="scope must be agent or workflow.")
    if body.scope == "agent":
        subject = select.agent_subject(name=body.name, description=body.description, tier=body.tier, model=body.model,
                                       tools=body.tools, connectors=body.connectors, instructions=body.instructions)
    else:
        subject = select.workflow_subject(body.definition or {"name": body.name, "description": body.description},
                                          goal=body.description)
    return await select.select_rules(client, body.scope, subject, phase=f"rule suggestion ({body.scope})")


# ---- one rule (after the fixed paths)
@router.patch("/{rule_id}")
async def update_rule(rule_id: str, body: RuleUpdate) -> Dict[str, Any]:
    return await _guard(store.update_rule, rule_id, body.model_dump(exclude_unset=True))


@router.delete("/{rule_id}")
async def delete_rule(rule_id: str) -> Dict[str, Any]:
    if not await _guard(store.delete_rule, rule_id):
        raise HTTPException(status_code=404, detail="Rule not found.")
    return {"deleted": rule_id}


@router.post("/{rule_id}/restore")
async def restore_rule(rule_id: str) -> Dict[str, Any]:
    defaults = seed.defaults_for(rule_id)
    if defaults is None:
        raise HTTPException(status_code=404, detail="Only recommended rules have a default to restore.")
    return await _guard(store.replace_rule, rule_id, defaults)
