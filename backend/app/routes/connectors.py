"""Connectors: MCP servers in the platform's connector registry, whose credentials the
backend keeps in the vault and whose tools it calls — register, read, update, delete,
list and test tools, OAuth and credentials (including values taken from the vault), and
activation. Vault values are resolved on the server, so a credential never passes
through the browser. Separate from ``/api/mcp/*`` (the Tool Service's own registry)."""
import asyncio
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.services import connector_service, delete_rules

router = APIRouter(prefix="/connectors", tags=["connectors"])


class AuthData(BaseModel):
    client_id: str
    client_secret: str


class CreateConnectorRequest(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    description: str = ""
    server: str
    icon_url: Optional[str] = None
    system_prompt: Optional[str] = None
    visibility: Literal["shared_org", "shared_workspace", "private"] = "shared_org"
    headers: Optional[Dict[str, str]] = None
    auth_data: Optional[AuthData] = None


class UpdateConnectorRequest(BaseModel):
    name: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    description: Optional[str] = None
    icon_url: Optional[str] = None
    system_prompt: Optional[str] = None
    connection_config: Optional[Dict[str, Any]] = None


class ToolCallRequest(BaseModel):
    arguments: Dict[str, Any] = Field(default_factory=dict)
    credentials_name: Optional[str] = None


class CredentialsRequest(BaseModel):
    name: str = "default"
    credentials: Dict[str, Any] = Field(default_factory=dict)
    is_default: bool = True
    vault_fields: Dict[str, str] = Field(default_factory=dict)


class ActivationRequest(BaseModel):
    active: bool = True
    include: Optional[List[str]] = None
    exclude: Optional[List[str]] = None
    requires_confirmation: Optional[List[str]] = None
    skip_confirmation: Optional[List[str]] = None


def _from_vault(connector_id: str, fields: Dict[str, str]) -> Dict[str, str]:
    from app.vault import store as vault

    names: Dict[str, str] = {}
    for field, ref in fields.items():
        entry = vault.get_secret(ref)
        if entry is None:
            raise LookupError(f"Vault entry '{ref}' not found.")
        names[field] = entry["name"]
    res = vault.resolve(list(names.values()), consumer=f"connector:{connector_id}", actor="user")
    missing = [f"{n} ({res.problems.get(n, 'missing')})" for n in names.values() if n not in res.values]
    if missing:
        raise ValueError(f"Vault could not supply {', '.join(missing)}, so the credentials were not saved.")
    return {field: res.values[name] for field, name in names.items()}


@router.get("")
async def list_connectors(page_size: int = 200, cursor: Optional[str] = None) -> Dict[str, Any]:
    return await connector_service.list_connectors(page_size=page_size, cursor=cursor)


@router.get("/oauth/callback")
async def oauth_callback(code: str = "", state: str = "") -> RedirectResponse:
    from app.providers.google import connector_oauth

    if not code or not state:
        raise HTTPException(status_code=400, detail="The sign-in did not return a code.")
    try:
        result = await connector_oauth.complete(state, code)
    except Exception as exc:  # noqa: BLE001 - an expired or replayed state
        raise HTTPException(status_code=400, detail=f"The connection could not be completed: {exc}")
    target = result.get("redirect_after") or "/connectors"
    return RedirectResponse(url=target + ("&" if "?" in target else "?") + "connected=1", status_code=302)


@router.get("/{connector_id}")
async def get_connector(connector_id: str) -> Dict[str, Any]:
    return await connector_service.get_connector(connector_id)


@router.post("")
async def create_connector(body: CreateConnectorRequest) -> Dict[str, Any]:
    data = body.model_dump(exclude_none=True)
    auth = data.pop("auth_data", None)
    if auth:
        data.update(auth)
    return await connector_service.create_connector(data)


@router.patch("/{connector_id}")
async def update_connector(connector_id: str, body: UpdateConnectorRequest) -> Dict[str, Any]:
    return await connector_service.update_connector(connector_id, body.model_dump(exclude_none=True))


@router.delete("/{connector_id}")
async def delete_connector(connector_id: str) -> Dict[str, Any]:
    result = await connector_service.delete_connector(connector_id)
    if isinstance(result, dict) and not result.get("error"):
        result = {**result, "graph": await asyncio.to_thread(delete_rules.forget_in_graph, "connector", connector_id)}
    return result


@router.get("/{connector_id}/tools")
async def list_tools(connector_id: str, credentials_name: Optional[str] = None) -> Dict[str, Any]:
    tools = await connector_service.list_connector_tools(connector_id, credentials_name)
    return {"tools": tools, "count": len(tools)}


@router.post("/{connector_id}/tools/{tool}/call")
async def call_tool(connector_id: str, tool: str, body: ToolCallRequest) -> Dict[str, Any]:
    result = await connector_service.call_connector_tool(connector_id, tool, body.arguments, body.credentials_name)
    return {"result": result, "output": connector_service.flatten_tool_result(result)}


@router.get("/{connector_id}/authentication")
async def auth_methods(connector_id: str) -> Dict[str, Any]:
    return {"methods": await connector_service.get_auth_methods(connector_id)}


@router.get("/{connector_id}/auth-url")
async def auth_url(connector_id: str, credentials_name: str = "default", scope: str = "workspace",
                   redirect_after: Optional[str] = None) -> Dict[str, Any]:
    return await connector_service.get_auth_url(connector_id, credentials_name, scope, redirect_after)


@router.get("/{connector_id}/credentials")
async def list_credentials(connector_id: str, scope: str = Query("user")) -> Dict[str, Any]:
    creds = await connector_service.list_credentials(connector_id, scope)
    return {"credentials": creds, "scope": scope, "count": len(creds)}


@router.post("/{connector_id}/credentials")
async def set_credentials(connector_id: str, body: CredentialsRequest, scope: str = Query("user")) -> Dict[str, Any]:
    credentials = dict(body.credentials)
    if body.vault_fields:
        try:
            credentials.update(await asyncio.to_thread(_from_vault, connector_id, body.vault_fields))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    return await connector_service.set_credentials(connector_id, credentials, body.name, scope, body.is_default)


@router.delete("/{connector_id}/credentials")
async def delete_credentials(connector_id: str, scope: str = Query("user"),
                             credentials_name: Optional[str] = None) -> Dict[str, Any]:
    if credentials_name:
        return await connector_service.delete_credentials(connector_id, credentials_name, scope)
    names = [c.get("name") for c in await connector_service.list_credentials(connector_id, scope)]
    for name in names:
        await connector_service.delete_credentials(connector_id, name, scope)
    return {"deleted": True, "count": len(names)}


@router.post("/{connector_id}/activation")
async def set_activation(connector_id: str, body: ActivationRequest,
                         scope: str = Query("organization")) -> Dict[str, Any]:
    config = {k: v for k, v in body.model_dump().items() if k != "active" and v is not None}
    return await connector_service.set_activation(connector_id, scope, body.active, config or None)
