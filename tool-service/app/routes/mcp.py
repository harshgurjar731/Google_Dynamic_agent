"""MCP server management: register, list, delete, disconnect and reconnect
servers, discover their tools, execute a tool through MCP, and check health.

Always mounted when importable, whatever MCP_SERVERS_ENABLED says.
"""
from typing import Any, Dict

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.services.mcp_manager import mcp_manager

router = APIRouter(prefix="/mcp", tags=["mcp"])


class RegisterServerRequest(BaseModel):
    name: str
    url: str
    protocol: str = "mcp-v1"
    description: str = ""


class MCPExecuteRequest(BaseModel):
    arguments: Dict[str, Any] = Field(default_factory=dict)


def _or_404(result: Dict[str, Any]) -> Dict[str, Any]:
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.get("/servers")
def list_servers() -> Dict[str, Any]:
    servers = mcp_manager.list_servers()
    return {"servers": servers, "count": len(servers)}


@router.post("/servers")
async def register_server(body: RegisterServerRequest) -> Dict[str, Any]:
    result = await run_in_threadpool(mcp_manager.register_server, body.name, body.url, body.protocol, body.description)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.delete("/servers/{name}")
def delete_server(name: str) -> Dict[str, Any]:
    return _or_404(mcp_manager.delete_server(name))


@router.post("/servers/{name}/disconnect")
def disconnect_server(name: str) -> Dict[str, Any]:
    return _or_404(mcp_manager.disconnect_server(name))


@router.post("/servers/{name}/reconnect")
async def reconnect_server(name: str) -> Dict[str, Any]:
    return _or_404(await run_in_threadpool(mcp_manager.reconnect_server, name))


@router.get("/servers/{name}/tools")
async def server_tools(name: str) -> Dict[str, Any]:
    return _or_404(await run_in_threadpool(mcp_manager.get_server_tools, name))


@router.post("/execute/{server}/{tool}")
async def execute_mcp_tool(server: str, tool: str, body: MCPExecuteRequest) -> Dict[str, Any]:
    result = await run_in_threadpool(mcp_manager.execute_tool, server, tool, body.arguments)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.post("/health-check")
async def health_check() -> Dict[str, Any]:
    return {"servers": await run_in_threadpool(mcp_manager.health_check_all)}
