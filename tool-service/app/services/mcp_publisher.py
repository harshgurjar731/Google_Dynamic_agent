"""Deploy an approved tool's code to a remote MCP server and register that
server as a connector in the backend.

Registration goes through the backend's internal API
(`POST {BACKEND_INTERNAL_URL}/api/internal/connectors`, header
`X-Internal-Token`), which is idempotent by name and activates the connector
for the workspace. The connector lands in the Default workspace unless one is
named.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


async def deploy_to_mcp_server(server_url: str, tool_name: str, source_code: str, schema: dict[str, Any]) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{server_url.rstrip('/')}/deploy",
                                 json={"name": tool_name, "source_code": source_code, "schema": schema})
        resp.raise_for_status()
        return resp.json()


async def ensure_connector_registered(server_url: str, server_name: str, workspace_id: Optional[str] = None) -> str:
    token = (settings.INTERNAL_API_TOKEN or "").strip()
    if not token:
        logger.warning("INTERNAL_API_TOKEN is not set; MCP server '%s' was not registered as a connector", server_name)
        return ""
    body: dict[str, Any] = {
        "name": server_name,
        "description": f"Tools published by the Tool Service to {server_name}",
        "server": server_url,
        "activate": True,
    }
    if workspace_id:
        body["workspace_id"] = workspace_id
    url = f"{settings.BACKEND_INTERNAL_URL.rstrip('/')}/api/internal/connectors"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(url, json=body, headers={"X-Internal-Token": token})
        resp.raise_for_status()
        return str(resp.json().get("id") or "")
