"""MCP server registry and client (Streamable HTTP, JSON-RPC 2.0).

Registration, the initialise handshake, tool discovery (JSON or SSE answers),
tool proxying, health checks and enable/disable, persisted to a JSON registry
file (MCP_REGISTRY_PATH). Plain HTTP via httpx — no MCP SDK.

Known gaps (recorded in the description): `tools/call` is sent without the
handshake's Mcp-Session-Id; `healthy` and `tools` are not persisted, so after a
restart servers read as unhealthy until a health check or reconnect runs.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-03-26"
CLIENT_INFO = {"name": "DynamicAgentToolService", "version": "1.0.0"}
_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


@dataclass
class MCPServerInfo:
    name: str
    url: str
    protocol: str = "mcp-v1"
    enabled: bool = True
    description: str = ""
    registered_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    healthy: bool = False
    tools: list[dict[str, Any]] = field(default_factory=list)

    def persisted(self) -> dict[str, Any]:
        return {"name": self.name, "url": self.url, "protocol": self.protocol, "enabled": self.enabled,
                "description": self.description, "registered_at": self.registered_at}


def _parse_sse_response(text: str) -> Optional[dict[str, Any]]:
    for line in text.splitlines():
        if line.startswith("data:"):
            payload = line[5:].strip()
            if not payload:
                continue
            try:
                return json.loads(payload)
            except ValueError:
                continue
    return None


def _extract_response(resp: httpx.Response) -> Optional[dict[str, Any]]:
    ctype = resp.headers.get("content-type", "")
    if "text/event-stream" in ctype:
        return _parse_sse_response(resp.text)
    if not resp.text.strip():
        return None
    try:
        return resp.json()
    except ValueError:
        return _parse_sse_response(resp.text)


class MCPManager:
    def __init__(self, registry_path: Optional[str] = None):
        self.registry_path = registry_path or settings.MCP_REGISTRY_PATH
        self.servers: dict[str, MCPServerInfo] = {}
        self._load_registry()

    # ── registry file ──

    def _load_registry(self) -> None:
        try:
            with open(self.registry_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            logger.warning("could not read MCP registry %s: %s", self.registry_path, e)
            return
        for s in data.get("servers") or []:
            try:
                info = MCPServerInfo(name=s["name"], url=s["url"], protocol=s.get("protocol", "mcp-v1"),
                                     enabled=bool(s.get("enabled", True)), description=s.get("description", ""),
                                     registered_at=s.get("registered_at") or datetime.now(timezone.utc).isoformat())
                self.servers[info.name] = info
            except KeyError:
                continue

    def _save_registry(self) -> None:
        directory = os.path.dirname(self.registry_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.registry_path, "w", encoding="utf-8") as fh:
            json.dump({"servers": [s.persisted() for s in self.servers.values()]}, fh, indent=2)

    # ── listing ──

    def list_servers(self) -> list[dict[str, Any]]:
        return [
            {"name": s.name, "url": s.url, "protocol": s.protocol, "enabled": s.enabled, "healthy": s.healthy,
             "description": s.description, "tools_count": len(s.tools), "created_at": s.registered_at}
            for s in self.servers.values()
        ]

    # ── protocol ──

    def _initialize_and_discover(self, server: MCPServerInfo) -> tuple[bool, list[dict[str, Any]]]:
        try:
            with httpx.Client(timeout=20, verify=True) as client:
                init = client.post(server.url, headers=_HEADERS, json={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO},
                })
                init.raise_for_status()
                if _extract_response(init) is None:
                    return False, []
                headers = dict(_HEADERS)
                session_id = init.headers.get("mcp-session-id")
                if session_id:
                    headers["Mcp-Session-Id"] = session_id
                client.post(server.url, headers=headers,
                            json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                listed = client.post(server.url, headers=headers,
                                     json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                listed.raise_for_status()
                body = _extract_response(listed) or {}
                tools = (body.get("result") or {}).get("tools") or []
                return True, tools
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("MCP handshake with %s (%s) failed: %s", server.name, server.url, e)
            return False, []

    def register_server(self, name: str, url: str, protocol: str = "mcp-v1", description: str = "") -> dict[str, Any]:
        name = (name or "").strip()
        url = (url or "").strip().rstrip("/")
        if not name or not url:
            return {"error": "name and url are required"}
        previous = self.servers.get(name)
        info = MCPServerInfo(name=name, url=url, protocol=protocol, description=description,
                             registered_at=previous.registered_at if previous else datetime.now(timezone.utc).isoformat())
        ok, tools = self._initialize_and_discover(info)
        info.healthy, info.tools = ok, tools
        self.servers[name] = info
        self._save_registry()
        return {"name": name, "url": url, "healthy": ok, "tools": tools, "tools_count": len(tools)}

    def execute_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        server = self.servers.get(server_name)
        if server is None:
            return {"error": f"MCP server '{server_name}' is not registered"}
        if not server.enabled:
            return {"error": f"MCP server '{server_name}' is disabled"}
        try:
            with httpx.Client(timeout=30, verify=True) as client:
                resp = client.post(server.url, headers=_HEADERS, json={
                    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": tool_name, "arguments": arguments or {}},
                })
                resp.raise_for_status()
                body = _extract_response(resp) or {}
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("MCP call %s/%s failed: %s", server_name, tool_name, e)
            return {"error": f"MCP call failed: {e}"}
        if body.get("error"):
            return {"error": body["error"]}
        return {"result": body.get("result"), "server": server_name, "tool": tool_name}

    # ── health and connection ──

    def health_check_all(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for server in self.servers.values():
            if not server.enabled:
                out[server.name] = {"healthy": False, "enabled": False}
                continue
            ok, tools = self._initialize_and_discover(server)
            server.healthy = ok
            if ok:
                server.tools = tools
            out[server.name] = {"healthy": ok, "enabled": True, "tools_count": len(server.tools)}
        return out

    def disconnect_server(self, name: str) -> dict[str, Any]:
        server = self.servers.get(name)
        if server is None:
            return {"error": f"MCP server '{name}' is not registered"}
        server.enabled = False
        server.healthy = False
        self._save_registry()
        return {"name": name, "enabled": False}

    def reconnect_server(self, name: str) -> dict[str, Any]:
        server = self.servers.get(name)
        if server is None:
            return {"error": f"MCP server '{name}' is not registered"}
        server.enabled = True
        ok, tools = self._initialize_and_discover(server)
        server.healthy, server.tools = ok, tools if ok else server.tools
        self._save_registry()
        return {"name": name, "enabled": True, "healthy": ok, "tools_count": len(server.tools)}

    def delete_server(self, name: str) -> dict[str, Any]:
        if self.servers.pop(name, None) is None:
            return {"error": f"MCP server '{name}' is not registered"}
        self._save_registry()
        return {"name": name, "deleted": True}

    def get_server_tools(self, name: str) -> dict[str, Any]:
        server = self.servers.get(name)
        if server is None:
            return {"error": f"MCP server '{name}' is not registered"}
        if server.healthy and server.enabled:
            ok, tools = self._initialize_and_discover(server)
            server.healthy = ok
            if ok:
                server.tools = tools
            self._save_registry()
        return {"server": name, "tools": server.tools, "count": len(server.tools)}


mcp_manager = MCPManager()
