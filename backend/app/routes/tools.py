"""The backend's tool API. Most of it proxies to the Tool Service: dynamic tools and
activities, their versions, approval, testing and synthesis, and the Tool Service's own
MCP registry. The listing adds the backend's native tools (``native-<name>``) and the
built-in agent capabilities (``builtin-<name>``), and deletion applies the delete rules.

Literal routes (``/tools/pending``, ``/tools/by-hash/…``, ``/tools/synthesize``) are
declared before ``/tools/{tool_id}``: FastAPI matches in declaration order."""
import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.dependencies import get_ai_client
from app.services import delete_rules, tool_registry, tool_testing
from app.services.tool_resolver import tool_resolver

router = APIRouter(tags=["tools"])

_NATIVE_SOURCE = "# Native backend tool. Code is hardcoded in the backend for security and cannot be edited here."
_FIXED_PREFIXES = ("native-", "builtin-")


class UpdateBody(BaseModel):
    source_code: Optional[str] = None
    description: Optional[str] = None
    purpose: Optional[str] = None


class RejectBody(BaseModel):
    reason: Optional[str] = None


class TestBody(BaseModel):
    arguments: Any = Field(default_factory=dict)
    example_index: Optional[int] = None
    allow_side_effects: bool = False


class SynthesizeBody(BaseModel):
    task: str
    purpose: str = "tool"


class ExecuteBody(BaseModel):
    arguments: Dict[str, Any] = Field(default_factory=dict)


class PublishBody(BaseModel):
    server_name: Optional[str] = None


def _is_fixed(tool_id: str) -> bool:
    return str(tool_id).startswith(_FIXED_PREFIXES)


def _numeric(tool_id: str, message: str = "Only synthesized tools have versions.") -> int:
    try:
        return int(tool_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=message)


def _native_entries() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for name in tool_registry.NATIVE_EXECUTORS:
        spec = tool_registry.FUNCTION_TOOLS.get(name)
        fn = (spec or {}).get("function") or {}
        if not fn:
            continue
        out.append({"id": f"native-{name}", "name": name, "version": "1.0.0", "status": "approved",
                    "description": fn.get("description") or "", "schema_json": fn.get("parameters") or {},
                    "source_code": _NATIVE_SOURCE, "purpose": "tool", "native": True})
    return out


def _builtin_entries() -> List[Dict[str, Any]]:
    return [{"id": f"builtin-{name}", "name": name, "version": "1.0.0", "status": "approved",
             "description": f"Built-in capability: {spec.get('type') or name}", "schema_json": {},
             "source_code": "", "purpose": "tool", "builtin": True}
            for name, spec in tool_registry.BUILTIN_TOOLS.items()]


async def _full_listing() -> List[Dict[str, Any]]:
    return [*(await tool_resolver.list_tools()), *_native_entries(), *_builtin_entries()]


def _proxied(result: Any, status: int = 400) -> Any:
    """Tool Service errors arrive as ``{"error": ...}``; surface them as an HTTP error."""
    if isinstance(result, dict) and result.get("error") and len(result) == 1:
        raise HTTPException(status_code=status, detail=result["error"])
    return result


# --------------------------------------------------------------------------- literal routes first
@router.get("/tools/pending")
async def pending_tools() -> Dict[str, Any]:
    tools = await tool_resolver.get_pending_tools()
    return {"tools": tools, "count": len(tools)}


@router.get("/tools/by-hash/{content_hash}")
async def tool_by_hash(content_hash: str) -> Dict[str, Any]:
    tool = await tool_resolver.get_tool_by_content_hash(content_hash)
    if not tool or tool.get("error"):
        raise HTTPException(status_code=404, detail="No tool has that content hash.")
    return tool


@router.post("/tools/synthesize")
async def synthesize(body: SynthesizeBody) -> Dict[str, Any]:
    if not body.task.strip():
        raise HTTPException(status_code=422, detail="Describe the task the tool should do.")
    if body.purpose not in ("tool", "activity"):
        raise HTTPException(status_code=422, detail="purpose must be 'tool' or 'activity'.")
    return await tool_resolver.synthesize_from_task(body.task, purpose=body.purpose)


@router.get("/tools")
async def list_tools() -> Dict[str, Any]:
    tools = await _full_listing()
    return {"tools": tools, "count": len(tools)}


# --------------------------------------------------------------------------- one tool
@router.get("/tools/{tool_id}")
async def get_tool(tool_id: str) -> Dict[str, Any]:
    for t in await _full_listing():
        if str(t.get("id")) == tool_id:
            return t
    for t in await tool_resolver.get_pending_tools():
        if str(t.get("id")) == tool_id:
            return t
    if tool_id.isdigit():
        record = await tool_resolver.get_tool(int(tool_id))
        if record and not record.get("error"):
            return record
    raise HTTPException(status_code=404, detail="Tool not found.")


@router.get("/tools/{name}/versions")
async def tool_versions(name: str) -> Dict[str, Any]:
    versions = await tool_resolver.get_tool_versions(name)
    versions.sort(key=lambda v: (v.get("created_at") or "", v.get("id") or 0), reverse=True)
    return {"name": name, "versions": versions, "count": len(versions)}


@router.post("/tools/{tool_id}/approve")
async def approve(tool_id: str) -> Any:
    result = _proxied(await tool_resolver.approve_tool(_numeric(tool_id, "Only synthesized tools can be approved.")))
    await tool_registry.refresh_dynamic_tools()
    return result


@router.post("/tools/{tool_id}/reject")
async def reject(tool_id: str, body: Optional[RejectBody] = None) -> Any:
    return _proxied(await tool_resolver.reject_tool(_numeric(tool_id, "Only synthesized tools can be rejected."),
                                                    body.reason if body else None))


@router.post("/tools/{tool_id}/activate")
async def activate(tool_id: str) -> Any:
    result = _proxied(await tool_resolver.activate_tool(_numeric(tool_id)))
    await tool_registry.refresh_dynamic_tools()
    return result


@router.put("/tools/{tool_id}")
async def update_tool(tool_id: str, body: UpdateBody) -> Any:
    if _is_fixed(tool_id):
        raise HTTPException(status_code=400, detail="Cannot edit native or built-in tools.")
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="Nothing to change.")
    return _proxied(await tool_resolver.update_tool(_numeric(tool_id, "Unknown tool id."), changes))


@router.delete("/tools/{tool_id}")
async def delete_tool(tool_id: str, client: Any = Depends(get_ai_client)) -> Any:
    if _is_fixed(tool_id):
        return JSONResponse(status_code=400, content={"error": "Cannot delete native or built-in tools."})
    numeric = _numeric(tool_id, "Unknown tool id.")
    record = await tool_resolver.get_tool(numeric)
    if not record or record.get("error"):
        raise HTTPException(status_code=404, detail="Tool not found.")
    status = (record.get("status") or "").lower()
    if status in ("pending", "rejected"):
        result = _proxied(await tool_resolver.delete_tool(numeric))
        return {**(result if isinstance(result, dict) else {}), "deleted": numeric, "detached_from": []}

    name = record.get("name") or ""
    purpose = record.get("purpose") or "tool"
    try:
        await asyncio.to_thread(delete_rules.check_tool_deletable, name, purpose)
    except delete_rules.InUse as exc:
        raise HTTPException(status_code=409, detail={"message": exc.message, "users": exc.users})
    detached: List[str] = []
    if purpose != "activity":
        try:
            detached = await delete_rules.detach_tool_from_agents(client, name)
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
    result = _proxied(await tool_resolver.delete_tool(numeric))
    await asyncio.to_thread(delete_rules.forget_in_graph, "tool", name)
    await tool_registry.refresh_dynamic_tools()
    return {**(result if isinstance(result, dict) else {}), "deleted": numeric, "name": name,
            "detached_from": detached}


@router.post("/tools/{tool_id}/test")
async def test_tool(tool_id: str, body: TestBody) -> Dict[str, Any]:
    numeric = _numeric(tool_id, "Only synthesized tools can be tested here.")
    if not isinstance(body.arguments, dict):
        raise HTTPException(status_code=422, detail="arguments must be a JSON object.")
    try:
        return await tool_testing.run_test(numeric, body.arguments, body.example_index, body.allow_side_effects)
    except tool_testing.TestRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/tools/{tool_id}/publish-mcp")
async def publish_mcp(tool_id: str, body: Optional[PublishBody] = None) -> Any:
    options = body.model_dump(exclude_none=True) if body else {}
    return _proxied(await tool_resolver.publish_tool_to_mcp(_numeric(tool_id, "Unknown tool id."), **options))


# --------------------------------------------------------------------------- the Tool Service's MCP registry
@router.get("/mcp/servers")
async def mcp_servers() -> Any:
    return await tool_resolver.list_mcp_servers()


@router.post("/mcp/servers")
async def register_mcp(config: Dict[str, Any]) -> Any:
    return await tool_resolver.register_mcp_server(config)


@router.post("/mcp/health-check")
async def mcp_health() -> Any:
    return await tool_resolver.mcp_health_check()


@router.delete("/mcp/servers/{name}")
async def delete_mcp(name: str) -> Any:
    return await tool_resolver.delete_mcp_server(name)


@router.post("/mcp/servers/{name}/disconnect")
async def disconnect_mcp(name: str) -> Any:
    return await tool_resolver.disconnect_mcp_server(name)


@router.post("/mcp/servers/{name}/reconnect")
async def reconnect_mcp(name: str) -> Any:
    return await tool_resolver.reconnect_mcp_server(name)


@router.get("/mcp/servers/{name}/tools")
async def mcp_server_tools(name: str) -> Any:
    return await tool_resolver.get_mcp_server_tools(name)


@router.post("/mcp/execute/{server}/{tool}")
async def execute_mcp(server: str, tool: str, body: Optional[ExecuteBody] = None) -> Any:
    return await tool_resolver.execute_mcp_tool(server, tool, body.arguments if body else {})
