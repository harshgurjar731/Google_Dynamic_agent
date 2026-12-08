"""Connector registry and MCP execution.

Register MCP servers, keep their credentials and activation per scope
(organization -> workspace -> user, the same order as ``connector_service.SCOPES``),
list and call their tools over Streamable HTTP. Credentials are vault secrets
named ``connector:<id>:<scope>:<owner>:<name>`` and never leave the backend process
(only the MCP server receives them). Tool errors (``isError``) are returned as
content, not raised; an unreachable server makes tool listing return ``[]``.

The MCP SDK changed its client API in 2.x (``streamable_http_client`` with an
``httpx2`` client) — ``_open`` supports both 1.x and 2.x.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from app.providers.errors import InvalidRequest, NotFound, Unavailable

logger = logging.getLogger(__name__)

SCOPES = ("organization", "workspace", "user")
DIRECTORY_FILE = Path(__file__).with_name("connector_directory.yaml")
TOOLS_TTL = 300.0
CALL_TIMEOUT = 60.0
CONNECT_TIMEOUT = 20.0

_tools_cache: Dict[Tuple[str, str], Tuple[float, List[Dict[str, Any]]]] = {}


# --------------------------------------------------------------------------- helpers
def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _ws(ctx: Any = None) -> Optional[str]:
    from app.auth.context import current_workspace_id

    return getattr(ctx, "workspace_id", None) or current_workspace_id()


def owner_for(scope: str, ctx: Any = None) -> str:
    if scope == "organization":
        return "org"
    if scope == "workspace":
        return _ws(ctx) or "default"
    from app.auth.context import current_principal

    p = current_principal()
    return p.id if p is not None else "system"


def vault_name(connector_id: str, scope: str, owner: str, name: str) -> str:
    return f"connector:{connector_id}:{scope}:{owner}:{name or 'default'}"


def _to_dict(row: Any, authenticated: Optional[bool] = None) -> Dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "title": row.title or row.name,
        "description": row.description or "",
        "server": row.server,
        "protocol": row.protocol or "mcp",
        "icon_url": row.icon_url,
        "system_prompt": row.system_prompt,
        "visibility": row.visibility or "shared_org",
        "auth_type": row.auth_type or "none",
        "oauth": _public_oauth(row.oauth),
        "is_directory": bool(row.is_directory),
        "is_authenticated": authenticated if authenticated is not None else (row.auth_type or "none") == "none",
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "modified_at": _iso(row.modified_at),
    }


def _public_oauth(oauth: Any) -> Optional[Dict[str, Any]]:
    if not oauth:
        return None
    return {k: v for k, v in dict(oauth).items() if k not in ("client_secret", "client_secret_ref")}


# --------------------------------------------------------------------------- vault access
def _vault_put(name: str, value: Dict[str, Any], service: str) -> str:
    from app.vault import store as vault

    text = json.dumps(value)
    try:
        existing = vault.get_secret(name)
    except Exception:
        existing = None
    if existing:
        vault.set_value(name, text)
    else:
        vault.create_secret(name=name, value=text, kind="token", service=service, label=name, origin="connector", sensitive=True)
    return name


def _vault_get(name: str, consumer: str = "connector") -> Optional[Dict[str, Any]]:
    from app.vault import store as vault

    res = vault.resolve([name], consumer=consumer, actor="system")
    raw = (getattr(res, "values", None) or {}).get(name)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"api_key": raw}


def _vault_delete(name: str) -> None:
    from app.vault import store as vault

    try:
        vault.delete_secret(name)
    except Exception as exc:
        logger.debug("vault delete %s skipped: %s", name, exc)


# --------------------------------------------------------------------------- directory
def load_directory() -> List[Dict[str, Any]]:
    try:
        data = yaml.safe_load(DIRECTORY_FILE.read_text(encoding="utf-8")) or {}
        return [c for c in (data.get("connectors") or []) if isinstance(c, dict) and c.get("name")]
    except Exception as exc:
        logger.warning("connector_directory.yaml could not be read: %s", exc)
        return []


def sync_directory(ctx: Any = None) -> int:
    """Insert missing directory connectors into the current workspace (start-up / first list)."""
    from app.providers.models import ProviderConnector, new_id

    entries = load_directory()
    if not entries:
        return 0
    db = _session()
    added = 0
    try:
        ws = _ws(ctx)
        for e in entries:
            q = db.query(ProviderConnector).filter(ProviderConnector.name == e["name"])
            if ws:
                q = q.filter(ProviderConnector.workspace_id == ws)
            if q.first() is not None:
                continue
            db.add(
                ProviderConnector(
                    id=new_id("conn"), workspace_id=ws, name=e["name"], title=e.get("title") or e["name"],
                    description=e.get("description") or "", server=e.get("server"), icon_url=e.get("icon_url"),
                    auth_type=e.get("auth_type") or "none", oauth=e.get("oauth"), is_directory=True,
                )
            )
            added += 1
        db.commit()
        return added
    finally:
        db.close()


# --------------------------------------------------------------------------- registry CRUD
def _load(db: Any, ctx: Any, id_or_name: str) -> Any:
    from app.providers.models import ProviderConnector

    q = db.query(ProviderConnector).filter((ProviderConnector.id == id_or_name) | (ProviderConnector.name == id_or_name))
    ws = _ws(ctx)
    if ws:
        q = q.filter(ProviderConnector.workspace_id == ws)
    row = q.first()
    if row is None:
        raise NotFound(message="Connector not found")
    return row


def _authenticated(db: Any, ctx: Any, row: Any) -> bool:
    from app.providers.models import ProviderConnectorCredential

    if (row.auth_type or "none") == "none":
        return True
    owners = [(s, owner_for(s, ctx)) for s in SCOPES]
    for scope, owner in owners:
        hit = db.query(ProviderConnectorCredential).filter_by(connector_id=row.id, scope=scope, owner_id=owner).first()
        if hit is not None:
            return True
    return False


def list_connectors(ctx: Any, page_size: int = 100, cursor: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.models import ProviderConnector

    try:
        sync_directory(ctx)
    except Exception as exc:
        logger.debug("directory sync skipped: %s", exc)
    db = _session()
    try:
        q = db.query(ProviderConnector)
        ws = _ws(ctx)
        if ws:
            q = q.filter(ProviderConnector.workspace_id == ws)
        if cursor:
            q = q.filter(ProviderConnector.id > cursor)
        size = max(1, min(int(page_size or 100), 500))
        rows = q.order_by(ProviderConnector.id).limit(size + 1).all()
        items = [_to_dict(r, _authenticated(db, ctx, r)) for r in rows[:size]]
        return {"items": items, "next_cursor": rows[size - 1].id if len(rows) > size else None}
    finally:
        db.close()


def get_connector(ctx: Any, id_or_name: str) -> Dict[str, Any]:
    db = _session()
    try:
        row = _load(db, ctx, id_or_name)
        return _to_dict(row, _authenticated(db, ctx, row))
    finally:
        db.close()


def create_connector(ctx: Any, data: Dict[str, Any]) -> Dict[str, Any]:
    from app.auth.context import current_actor
    from app.providers.models import ProviderConnector, new_id

    name = (data.get("name") or "").strip()
    if not name:
        raise InvalidRequest(status=422, message="A connector needs a name.")
    if not data.get("server"):
        raise InvalidRequest(status=422, message="A connector needs the MCP server URL.")
    db = _session()
    try:
        q = db.query(ProviderConnector).filter(ProviderConnector.name == name)
        ws = _ws(ctx)
        if ws:
            q = q.filter(ProviderConnector.workspace_id == ws)
        if q.first() is not None:
            raise InvalidRequest(status=409, message=f"A connector named {name} already exists.")
        cid = new_id("conn")
        oauth = dict(data.get("oauth") or {}) or None
        if oauth and oauth.get("client_secret"):
            ref = vault_name(cid, "organization", "org", "oauth_client")
            _vault_put(ref, {"client_secret": oauth.pop("client_secret")}, name)
            oauth["client_secret_ref"] = ref
        headers_ref = None
        if data.get("headers"):
            headers_ref = vault_name(cid, "organization", "org", "headers")
            _vault_put(headers_ref, {"headers": dict(data["headers"])}, name)
        row = ProviderConnector(
            id=cid, workspace_id=ws, name=name, title=data.get("title") or name, description=data.get("description") or "",
            server=data["server"], protocol=data.get("protocol") or "mcp", icon_url=data.get("icon_url"),
            system_prompt=data.get("system_prompt"), visibility=data.get("visibility") or "shared_org",
            auth_type=data.get("auth_type") or ("oauth2" if oauth else "none"), oauth=oauth, headers_ref=headers_ref,
            is_directory=bool(data.get("is_directory", False)), created_by=current_actor(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return _to_dict(row, _authenticated(db, ctx, row))
    finally:
        db.close()


def update_connector(ctx: Any, id_or_name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    db = _session()
    try:
        row = _load(db, ctx, id_or_name)
        for key in ("title", "description", "server", "icon_url", "system_prompt", "visibility", "auth_type"):
            if data.get(key) is not None:
                setattr(row, key, data[key])
        if data.get("oauth") is not None:
            oauth = dict(data["oauth"])
            if oauth.get("client_secret"):
                ref = vault_name(row.id, "organization", "org", "oauth_client")
                _vault_put(ref, {"client_secret": oauth.pop("client_secret")}, row.name)
                oauth["client_secret_ref"] = ref
            elif row.oauth and row.oauth.get("client_secret_ref"):
                oauth["client_secret_ref"] = row.oauth["client_secret_ref"]
            row.oauth = oauth
        if data.get("headers") is not None:
            row.headers_ref = row.headers_ref or vault_name(row.id, "organization", "org", "headers")
            _vault_put(row.headers_ref, {"headers": dict(data["headers"])}, row.name)
        row.modified_at = _now()
        db.commit()
        db.refresh(row)
        _forget_tools(row.id)
        return _to_dict(row, _authenticated(db, ctx, row))
    finally:
        db.close()


def delete_connector(ctx: Any, id_or_name: str) -> None:
    from app.providers.models import ProviderConnector, ProviderConnectorActivation, ProviderConnectorCredential

    db = _session()
    try:
        row = _load(db, ctx, id_or_name)
        if row.is_directory:
            raise InvalidRequest(status=400, message="Directory connectors cannot be deleted.")
        connector_id = row.id
        creds = db.query(ProviderConnectorCredential).filter_by(connector_id=row.id).all()
        refs = [c.vault_ref for c in creds] + [r for r in (row.headers_ref, (row.oauth or {}).get("client_secret_ref")) if r]
        db.query(ProviderConnectorCredential).filter_by(connector_id=row.id).delete(synchronize_session=False)
        db.query(ProviderConnectorActivation).filter_by(connector_id=row.id).delete(synchronize_session=False)
        db.query(ProviderConnector).filter_by(id=row.id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()
    for ref in refs:
        _vault_delete(ref)
    _forget_tools(connector_id)


# --------------------------------------------------------------------------- credentials
def list_credentials(ctx: Any, connector_id: str, scope: str = "workspace") -> List[Dict[str, Any]]:
    from app.providers.models import ProviderConnectorCredential

    db = _session()
    try:
        row = _load(db, ctx, connector_id)
        creds = db.query(ProviderConnectorCredential).filter_by(connector_id=row.id, scope=scope, owner_id=owner_for(scope, ctx)).all()
        return [{"name": c.name, "is_default": bool(c.is_default), "scope": c.scope, "created_at": _iso(c.created_at)} for c in creds]
    finally:
        db.close()


def set_credentials(ctx: Any, connector_id: str, scope: str, name: str, credentials: Dict[str, Any], is_default: bool = True) -> Dict[str, Any]:
    from app.providers.models import ProviderConnectorCredential

    if scope not in SCOPES:
        raise InvalidRequest(status=422, message=f"Unknown scope {scope}")
    db = _session()
    try:
        row = _load(db, ctx, connector_id)
        owner = owner_for(scope, ctx)
        ref = vault_name(row.id, scope, owner, name or "default")
        _vault_put(ref, dict(credentials), row.name)
        cred = db.query(ProviderConnectorCredential).filter_by(connector_id=row.id, scope=scope, owner_id=owner, name=name or "default").first()
        if cred is None:
            cred = ProviderConnectorCredential(workspace_id=_ws(ctx), connector_id=row.id, scope=scope, owner_id=owner, name=name or "default", vault_ref=ref)
            db.add(cred)
        cred.vault_ref = ref
        if is_default:
            db.query(ProviderConnectorCredential).filter_by(connector_id=row.id, scope=scope, owner_id=owner).update({"is_default": False})
            cred.is_default = True
        db.commit()
        _forget_tools(row.id)
        return {"name": cred.name, "scope": scope, "is_default": bool(cred.is_default)}
    finally:
        db.close()


def delete_credentials(ctx: Any, connector_id: str, scope: str, name: str) -> None:
    from app.providers.models import ProviderConnectorCredential

    db = _session()
    try:
        row = _load(db, ctx, connector_id)
        cred = db.query(ProviderConnectorCredential).filter_by(connector_id=row.id, scope=scope, owner_id=owner_for(scope, ctx), name=name).first()
        if cred is None:
            raise NotFound(message="Credentials not found")
        ref = cred.vault_ref
        db.delete(cred)
        db.commit()
    finally:
        db.close()
    _vault_delete(ref)
    _forget_tools(connector_id)


def _credential_ref(ctx: Any, connector_id: str, credentials_name: Optional[str]) -> Optional[Tuple[str, str, str, str]]:
    """(scope, owner, name, vault_ref) by scope order; a named credential wins."""
    from app.providers.models import ProviderConnectorCredential

    db = _session()
    try:
        for scope in SCOPES:
            owner = owner_for(scope, ctx)
            q = db.query(ProviderConnectorCredential).filter_by(connector_id=connector_id, scope=scope, owner_id=owner)
            cred = q.filter_by(name=credentials_name).first() if credentials_name else (q.filter_by(is_default=True).first() or q.first())
            if cred is not None:
                return scope, owner, cred.name, cred.vault_ref
        return None
    finally:
        db.close()


async def _headers(ctx: Any, row: Dict[str, Any], credentials_name: Optional[str]) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    if row.get("_headers_ref"):
        static = await asyncio.to_thread(_vault_get, row["_headers_ref"])
        headers.update((static or {}).get("headers") or {})
    ref = await asyncio.to_thread(_credential_ref, ctx, row["id"], credentials_name)
    if ref is None:
        return headers
    scope, owner, name, vault_ref = ref
    if row.get("auth_type") == "oauth2":
        from app.providers.google import connector_oauth

        token = await connector_oauth.token_for(ctx, row, scope, owner, name)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers
    secret = await asyncio.to_thread(_vault_get, vault_ref) or {}
    if secret.get("headers"):
        headers.update(secret["headers"])
    key = secret.get("api_key") or secret.get("token") or secret.get("access_token")
    if key:
        headers.setdefault("Authorization", f"Bearer {key}")
    return headers


# --------------------------------------------------------------------------- activation
def set_activation(ctx: Any, connector_id: str, scope: str, active: bool, tool_configuration: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from app.providers.models import ProviderConnectorActivation

    db = _session()
    try:
        row = _load(db, ctx, connector_id)
        owner = owner_for(scope, ctx)
        act = db.query(ProviderConnectorActivation).filter_by(connector_id=row.id, scope=scope, owner_id=owner).first()
        if act is None:
            act = ProviderConnectorActivation(workspace_id=_ws(ctx), connector_id=row.id, scope=scope, owner_id=owner)
            db.add(act)
        act.active = bool(active)
        if tool_configuration is not None:
            act.tool_configuration = dict(tool_configuration)
        act.updated_at = _now()
        db.commit()
        return {"connector_id": row.id, "scope": scope, "active": act.active, "tool_configuration": act.tool_configuration}
    finally:
        db.close()


def activation(ctx: Any, connector_id: str) -> Dict[str, Any]:
    """Effective activation: the most specific scope with a row wins (user > workspace > organization)."""
    from app.providers.models import ProviderConnectorActivation

    db = _session()
    try:
        result = {"active": True, "tool_configuration": None}
        for scope in SCOPES:
            act = db.query(ProviderConnectorActivation).filter_by(connector_id=connector_id, scope=scope, owner_id=owner_for(scope, ctx)).first()
            if act is not None:
                result = {"active": bool(act.active), "tool_configuration": act.tool_configuration}
        return result
    finally:
        db.close()


def is_active(ctx: Any, connector_id: str) -> bool:
    return bool(activation(ctx, connector_id)["active"])


def get_auth_methods(ctx: Any, connector_id: str) -> List[str]:
    row = get_connector(ctx, connector_id)
    return [row["auth_type"] or "none"]


async def get_auth_url(ctx: Any, connector_id: str, credentials_name: str = "default", scope: str = "workspace", redirect_after: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.google import connector_oauth

    row = await asyncio.to_thread(_raw, ctx, connector_id)
    return await connector_oauth.start(ctx, row, scope, owner_for(scope, ctx), credentials_name, redirect_after)


def _raw(ctx: Any, id_or_name: str) -> Dict[str, Any]:
    db = _session()
    try:
        row = _load(db, ctx, id_or_name)
        d = _to_dict(row)
        d["oauth"] = dict(row.oauth or {}) or None
        d["_headers_ref"] = row.headers_ref
        return d
    finally:
        db.close()


# --------------------------------------------------------------------------- MCP
@contextlib.asynccontextmanager
async def _open(url: str, headers: Dict[str, str]):
    """An initialised MCP ClientSession over Streamable HTTP (MCP SDK 1.x or 2.x)."""
    from mcp import ClientSession
    from mcp.client import streamable_http as sh

    async with contextlib.AsyncExitStack() as stack:
        if hasattr(sh, "streamable_http_client") and hasattr(sh, "create_mcp_http_client"):
            http = sh.create_mcp_http_client(headers=headers or None)
            await stack.enter_async_context(http)
            streams = await stack.enter_async_context(sh.streamable_http_client(url, http_client=http))
        else:  # MCP SDK 1.x
            streams = await stack.enter_async_context(sh.streamablehttp_client(url, headers=headers or None, timeout=CONNECT_TIMEOUT))
        read, write = streams[0], streams[1]
        session = await stack.enter_async_context(ClientSession(read, write))
        await asyncio.wait_for(session.initialize(), timeout=CONNECT_TIMEOUT)
        yield session


def _dump(obj: Any) -> Any:
    dump = getattr(obj, "model_dump", None)
    return dump(mode="json", by_alias=True, exclude_none=True) if callable(dump) else obj


def _forget_tools(connector_id: str) -> None:
    for key in [k for k in _tools_cache if k[0] == connector_id]:
        _tools_cache.pop(key, None)


def _filter_tools(tools: List[Dict[str, Any]], config: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not config:
        return tools
    include = set(config.get("include") or [])
    exclude = set(config.get("exclude") or [])
    confirm = set(config.get("requires_confirmation") or [])
    skip = set(config.get("skip_confirmation") or [])
    out = []
    for t in tools:
        if include and t["name"] not in include:
            continue
        if t["name"] in exclude:
            continue
        t = dict(t)
        t["requires_confirmation"] = t["name"] in confirm and t["name"] not in skip
        out.append(t)
    return out


async def list_tools(ctx: Any, id_or_name: str, credentials_name: Optional[str] = None, apply_configuration: bool = True) -> List[Dict[str, Any]]:
    try:
        row = await asyncio.to_thread(_raw, ctx, id_or_name)
    except NotFound:
        return []
    key = (row["id"], credentials_name or "")
    hit = _tools_cache.get(key)
    if hit and time.monotonic() - hit[0] < TOOLS_TTL:
        tools = hit[1]
    else:
        try:
            headers = await _headers(ctx, row, credentials_name)
            async with _open(row["server"], headers) as session:
                result = await asyncio.wait_for(session.list_tools(), timeout=CONNECT_TIMEOUT)
            tools = []
            for t in getattr(result, "tools", None) or []:
                d = _dump(t)
                tools.append({"name": d.get("name"), "description": d.get("description") or "", "inputSchema": d.get("inputSchema") or d.get("input_schema") or {"type": "object", "properties": {}}})
            _tools_cache[key] = (time.monotonic(), tools)
        except Exception as exc:
            logger.info("MCP tools of %s unavailable: %s", row.get("name"), exc)
            return []
    if not apply_configuration:
        return tools
    act = await asyncio.to_thread(activation, ctx, row["id"])
    return _filter_tools(tools, act.get("tool_configuration"))


async def call_tool(ctx: Any, id_or_name: str, tool: str, arguments: Optional[Dict[str, Any]] = None, credentials_name: Optional[str] = None, workspace_id: Optional[str] = None) -> Dict[str, Any]:
    if workspace_id and getattr(ctx, "workspace_id", None) != workspace_id:
        from app.providers.context import context_for_workspace

        ctx = context_for_workspace(workspace_id)
    row = await asyncio.to_thread(_raw, ctx, id_or_name)
    headers = await _headers(ctx, row, credentials_name)
    try:
        async with _open(row["server"], headers) as session:
            result = await asyncio.wait_for(session.call_tool(tool, arguments or {}), timeout=CALL_TIMEOUT)
    except (asyncio.TimeoutError, TimeoutError):
        return {"content": [{"type": "text", "text": f"The connector tool {tool} timed out."}], "isError": True}
    except NotFound:
        raise
    except Exception as exc:
        logger.info("MCP call %s.%s failed: %s", row.get("name"), tool, exc)
        raise Unavailable(message="Cannot reach the connector's MCP server") from exc
    d = _dump(result) or {}
    return {"content": d.get("content") or [], "isError": bool(d.get("isError") or d.get("is_error")), "structuredContent": d.get("structuredContent")}


def describe_for_prompt(ctx: Any) -> List[Dict[str, Any]]:
    """Connector summaries for prompts (the connector named document_library is skipped)."""
    items = list_connectors(ctx).get("items", [])
    return [{"name": c["name"], "description": c["description"]} for c in items if c["name"] != "document_library"]


def purge_workspace(ctx: Any) -> int:
    from app.providers.models import ProviderConnector

    db = _session()
    try:
        ids = [r.id for r in db.query(ProviderConnector).filter(ProviderConnector.workspace_id == _ws(ctx)).all()]
    finally:
        db.close()
    for cid in ids:
        try:
            db2 = _session()
            try:
                row = _load(db2, ctx, cid)
                row.is_directory = False
                db2.commit()
            finally:
                db2.close()
            delete_connector(ctx, cid)
        except Exception as exc:
            logger.warning("connector %s purge failed: %s", cid, exc)
    return len(ids)
