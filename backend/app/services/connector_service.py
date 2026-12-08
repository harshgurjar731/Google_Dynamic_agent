"""Connector registry wrapper.

Connectors are MCP servers in the platform's connector registry
(``providers.google.connectors``): the backend holds their credentials (vault), lists
their tools and calls them over Streamable HTTP. This module also converts connector
selections to and from agent tool specs and renders the connector inventory for
planning prompts.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.exceptions import ProviderAPIError, provider_status

logger = logging.getLogger(__name__)

SCOPES = ("organization", "workspace", "user")  # broadest first: the resolution order
_TOOL_EQUIVALENT_CONNECTORS = {"document_library"}


def _ctx() -> Any:
    from app.providers.context import current_context

    return current_context()


def _fail(action: str, exc: Exception) -> ProviderAPIError:
    """A provider or transport failure as ``ProviderAPIError("Failed to <action>: <detail>")``."""
    if isinstance(exc, ProviderAPIError):
        return exc
    try:
        import httpx

        if isinstance(exc, httpx.ConnectError):
            return ProviderAPIError(f"Failed to {action}: cannot reach the Google Cloud APIs", 503)
        if isinstance(exc, httpx.HTTPStatusError):
            resp = exc.response
            detail = resp.text
            try:
                body = resp.json()
                if isinstance(body, dict):
                    detail = body.get("detail") or body.get("message") or detail
            except ValueError:
                pass
            status = resp.status_code if 400 <= resp.status_code < 500 else 502
            return ProviderAPIError(f"Failed to {action}: {detail}", status)
    except ImportError:  # pragma: no cover
        pass
    from app.providers.errors import ProviderError

    if isinstance(exc, ProviderError):
        status = provider_status(exc)
        message = exc.message
        if status == 503 and "connector" in action:
            message = "cannot reach the connector's MCP server"
        return ProviderAPIError(f"Failed to {action}: {message}", status, exc.details or None)
    return ProviderAPIError(f"Failed to {action}: {exc}", 502)


async def _request(action: str, fn: Any, *args: Any, **kw: Any) -> Any:
    """Run a registry call (sync in a thread, or async) and translate failures."""
    try:
        res = fn(*args, **kw)
        if asyncio.iscoroutine(res):
            res = await res
        return res
    except Exception as exc:  # noqa: BLE001
        raise _fail(action, exc) from exc


def _call_sync(action: str, fn: Any, *args: Any, **kw: Any) -> Any:
    try:
        return fn(*args, **kw)
    except Exception as exc:  # noqa: BLE001
        raise _fail(action, exc) from exc


# --------------------------------------------------------------------------- normalisers
def _directory_names() -> set:
    try:
        from app.providers.google import connectors

        return {(d.get("name") or "") for d in connectors.load_directory()}
    except Exception:  # noqa: BLE001
        return set()


def _normalise(raw: Dict[str, Any]) -> Dict[str, Any]:
    raw = raw or {}
    is_directory = bool(raw.get("is_directory")) or (raw.get("name") in _directory_names())
    return {
        "id": raw.get("id"),
        "name": raw.get("name") or "",
        "title": raw.get("title") or raw.get("name") or "",
        "description": raw.get("description") or "",
        "server": raw.get("server") or "",
        "icon_url": raw.get("icon_url"),
        "system_prompt": raw.get("system_prompt"),
        "protocol": raw.get("protocol") or "mcp",
        "visibility": raw.get("visibility") or "shared_org",
        "is_directory": is_directory,
        "is_authenticated": bool(raw.get("is_authenticated")),
        "active": bool(raw.get("active", True)),
        "auth_type": raw.get("auth_type") or "none",
        "supported_auth_methods": list(raw.get("supported_auth_methods") or [raw.get("auth_type") or "none"]),
        "tool_count": int(raw.get("tool_count") or 0),
        "created_at": raw.get("created_at"),
        "modified_at": raw.get("modified_at"),
    }


def _unwrap_list(data: Any) -> List[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "items", "connectors", "tools"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def _normalise_tool(raw: Dict[str, Any]) -> Dict[str, Any]:
    raw = raw or {}
    schema = raw.get("inputSchema") or raw.get("input_schema") or raw.get("parameters") or {}
    if not isinstance(schema, dict):
        schema = {}
    out = {
        "name": raw.get("name") or "",
        "description": raw.get("description") or "",
        "parameters": schema or {"type": "object", "properties": {}},
        "required": list(schema.get("required") or []),
    }
    if "requires_confirmation" in raw:
        out["requires_confirmation"] = bool(raw["requires_confirmation"])
    return out


# --------------------------------------------------------------------------- CRUD
async def list_connectors(page_size: int = 100, cursor: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.google import connectors

    ctx = _ctx()
    data = await _request("list connectors", asyncio.to_thread, connectors.list_connectors, ctx, page_size, cursor)
    items = []
    for raw in _unwrap_list(data):
        row = _normalise(raw)
        try:
            row["active"] = await asyncio.to_thread(connectors.is_active, ctx, row["id"])
        except Exception:  # noqa: BLE001
            pass
        items.append(row)
    items.sort(key=lambda c: (c["name"] or "").lower())
    return {"items": items, "count": len(items), "next_cursor": (data or {}).get("next_cursor")}


async def get_connector(connector_id: str) -> Dict[str, Any]:
    from app.providers.google import connectors

    ctx = _ctx()
    raw = await _request("get connector", asyncio.to_thread, connectors.get_connector, ctx, connector_id)
    row = _normalise(raw)
    try:
        row["active"] = await asyncio.to_thread(connectors.is_active, ctx, row["id"])
    except Exception:  # noqa: BLE001
        pass
    return row


async def _annotate_connector(connector_id: str, domains: Optional[Iterable[str]] = None) -> None:
    """Best effort: record what the connector provides (and serves) in the catalog."""
    try:
        from app.catalog import store as catalog_store

        await asyncio.to_thread(catalog_store.set_annotations, "connector", connector_id, "provides_capability",
                                ["capability.integration.read"], "connector_service")
        doms = [d for d in (domains or []) if d]
        if doms:
            await asyncio.to_thread(catalog_store.set_annotations, "connector", connector_id, "serves_domain",
                                    doms, "connector_service")
    except Exception as exc:  # noqa: BLE001
        logger.debug("connector annotation skipped for %s: %s", connector_id, exc)


async def create_connector(data: Dict[str, Any]) -> Dict[str, Any]:
    from app.providers.google import connectors

    body: Dict[str, Any] = {"name": data.get("name"), "description": data.get("description") or "",
                            "server": data.get("server")}
    for key in ("title", "icon_url", "system_prompt", "visibility", "headers", "auth_type", "oauth"):
        if data.get(key) is not None:
            body[key] = data[key]
    if data.get("client_id") and data.get("client_secret"):
        body["auth_data"] = {"client_id": data["client_id"], "client_secret": data["client_secret"]}
    raw = await _request("create connector", asyncio.to_thread, connectors.create_connector, _ctx(), body)
    row = _normalise(raw)
    await _annotate_connector(row["id"], data.get("domains"))
    return row


async def update_connector(connector_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    from app.providers.google import connectors

    changes = {k: v for k, v in (data or {}).items() if v is not None}
    if not changes:
        return await get_connector(connector_id)
    raw = await _request("update connector", asyncio.to_thread, connectors.update_connector, _ctx(),
                         connector_id, changes)
    return _normalise(raw)


async def delete_connector(connector_id: str) -> Dict[str, Any]:
    from app.providers.google import connectors

    await _request("delete connector", asyncio.to_thread, connectors.delete_connector, _ctx(), connector_id)
    return {"deleted": True, "id": connector_id}


# --------------------------------------------------------------------------- tools
async def list_connector_tools(connector_id: str, credentials_name: Optional[str] = None) -> List[Dict[str, Any]]:
    """``[]`` on failure: an unconnected connector having no tools is a normal state."""
    from app.providers.google import connectors

    try:
        tools = await connectors.list_tools(_ctx(), connector_id, credentials_name)
        return [_normalise_tool(t) for t in _unwrap_list(tools)]
    except Exception as exc:  # noqa: BLE001
        logger.info("tools of connector %s unavailable: %s", connector_id, exc)
        return []


async def call_connector_tool(connector_id: str, tool: str, args: Optional[Dict[str, Any]] = None,
                              credentials_name: Optional[str] = None,
                              workspace_id: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.google import connectors

    return await _request("call connector tool", connectors.call_tool, _ctx(), connector_id, tool,
                          args or {}, credentials_name, workspace_id)


def flatten_tool_result(result: Any) -> Any:
    """MCP ``{content: [...]}`` -> one text string when every block is text, else the list."""
    if not isinstance(result, dict) or "content" not in result:
        return result
    content = result.get("content") or []
    if not isinstance(content, list):
        return content
    if content and all(isinstance(b, dict) and b.get("type") == "text" for b in content):
        texts = [b.get("text") or "" for b in content]
        return texts[0] if len(texts) == 1 else "\n".join(texts)
    return content


# --------------------------------------------------------------------------- auth
async def get_auth_methods(connector_id: str) -> List[str]:
    from app.providers.google import connectors

    return await _request("get connector auth methods", asyncio.to_thread, connectors.get_auth_methods, _ctx(),
                          connector_id)


async def get_auth_url(connector_id: str, credentials_name: str = "default", scope: str = "workspace",
                       redirect_after: Optional[str] = None) -> Dict[str, Any]:
    """Fetched on demand: the URL lives about 10 minutes."""
    from app.providers.google import connectors

    _check_scope(scope)
    res = await _request("get connector auth url", connectors.get_auth_url, _ctx(), connector_id,
                         credentials_name, scope, redirect_after)
    return {"auth_url": (res or {}).get("auth_url"), "ttl": (res or {}).get("ttl", 600)}


# --------------------------------------------------------------------------- credentials
def _check_scope(scope: str) -> None:
    if scope not in SCOPES:
        raise ProviderAPIError(f"Unknown scope '{scope}'. Use one of: {', '.join(SCOPES)}.", 400)


async def list_credentials(connector_id: str, scope: str = "workspace") -> List[Dict[str, Any]]:
    from app.providers.google import connectors

    _check_scope(scope)
    return await _request("list connector credentials", asyncio.to_thread, connectors.list_credentials, _ctx(),
                          connector_id, scope)


async def set_credentials(connector_id: str, credentials: Dict[str, Any], name: str = "default",
                          scope: str = "workspace", is_default: bool = True) -> Dict[str, Any]:
    from app.providers.google import connectors

    _check_scope(scope)
    return await _request("set connector credentials", asyncio.to_thread, connectors.set_credentials, _ctx(),
                          connector_id, scope, name or "default", credentials or {}, is_default)


async def delete_credentials(connector_id: str, credentials_name: Optional[str] = None,
                             scope: str = "workspace") -> Dict[str, Any]:
    from app.providers.google import connectors

    _check_scope(scope)
    await _request("delete connector credentials", asyncio.to_thread, connectors.delete_credentials, _ctx(),
                   connector_id, scope, credentials_name or "default")
    return {"deleted": True}


# --------------------------------------------------------------------------- activation
async def set_activation(connector_id: str, scope: str = "organization", active: bool = True,
                         tool_configuration: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from app.providers.google import connectors

    _check_scope(scope)
    cfg = None
    if tool_configuration:
        cfg = {k: list(tool_configuration.get(k) or []) for k in
               ("include", "exclude", "requires_confirmation", "skip_confirmation")}
    return await _request("set connector activation", asyncio.to_thread, connectors.set_activation, _ctx(),
                          connector_id, scope, active, cfg)


# --------------------------------------------------------------------------- agent specs
def build_connector_tool_specs(connectors_: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    specs: List[Dict[str, Any]] = []
    for sel in connectors_ or []:
        if isinstance(sel, str):
            if sel:
                specs.append({"type": "connector", "connector_id": sel})
            continue
        if not isinstance(sel, dict):
            continue
        cid = sel.get("connector_id") or sel.get("id")
        if not cid:
            continue
        spec: Dict[str, Any] = {"type": "connector", "connector_id": cid}
        cfg = sel.get("tool_configuration") or {
            k: sel[k] for k in ("include", "exclude", "requires_confirmation") if sel.get(k)}
        cfg = {k: list(v) for k, v in (cfg or {}).items() if k in ("include", "exclude", "requires_confirmation") and v}
        if cfg:
            spec["tool_configuration"] = cfg
        specs.append(spec)
    return specs


def extract_connector_refs(tools: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    refs: List[Dict[str, Any]] = []
    for t in tools or []:
        d = t if isinstance(t, dict) else (t.model_dump() if hasattr(t, "model_dump") else getattr(t, "__dict__", {}))
        if (d or {}).get("type") != "connector" or not d.get("connector_id"):
            continue
        ref: Dict[str, Any] = {"connector_id": d["connector_id"]}
        if d.get("tool_configuration"):
            ref["tool_configuration"] = d["tool_configuration"]
        refs.append(ref)
    return refs


# --------------------------------------------------------------------------- prompts
async def describe_for_prompt(scope: Optional[Dict[str, Any]] = None) -> Tuple[str, List[str]]:
    """``(markdown lines or "(none available)", ids)``; never raises."""
    try:
        listing = await list_connectors()
        items = [c for c in listing["items"] if c.get("active", True)
                 and c.get("name") not in _TOOL_EQUIVALENT_CONNECTORS]
        if scope and scope.get("scoped"):
            try:
                from app.catalog import match

                keep = set(await asyncio.to_thread(match.filter_subjects, "connector", [c["id"] for c in items],
                                                   scope, "serves_domain", []))
                items = [c for c in items if c["id"] in keep]
            except Exception as exc:  # noqa: BLE001
                logger.debug("connector scope filter skipped: %s", exc)
        if not items:
            return "(none available)", []
        lines = []
        for c in items:
            flag = " [directory]" if c.get("is_directory") else ""
            if not c.get("is_authenticated"):
                flag += " [NOT AUTHENTICATED — do not attach]"
            lines.append(f"- {c['name']} (id: {c['id']}){flag}: {c.get('description') or c.get('title') or ''}".rstrip())
        return "\n".join(lines), [c["id"] for c in items]
    except Exception as exc:  # noqa: BLE001
        logger.info("connector inventory unavailable: %s", exc)
        return "(none available)", []
