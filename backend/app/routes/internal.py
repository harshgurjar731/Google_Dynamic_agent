"""Internal-only API for other platform services: the Tool Service publishes MCP servers
and registers them here as connectors. Never routed by Caddy (``/api/internal/*`` is a
404 there); the shared ``X-Internal-Token`` is the only guard, so ``auth/permissions.py``
lists the route as session-free. A duplicate name in the workspace returns the existing
connector (idempotent)."""
import hmac
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from app.config import settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", tags=["internal"])


def require_internal_token(x_internal_token: Optional[str] = Header(default=None)) -> None:
    expected = (settings.INTERNAL_API_TOKEN or "").strip()
    if not expected or not x_internal_token or not hmac.compare_digest(x_internal_token.encode("utf-8"),
                                                                       expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Forbidden.")


class ConnectorRegistration(BaseModel):
    name: str
    description: str = ""
    server: str
    workspace_id: Optional[str] = None
    activate: bool = True


async def _existing(name: str) -> Optional[Dict[str, Any]]:
    from app.services import connector_service

    cursor = None
    for _ in range(20):
        page = await connector_service.list_connectors(page_size=100, cursor=cursor)
        for c in page.get("items") or page.get("data") or []:
            if c.get("name") == name:
                return c
        cursor = page.get("next_cursor")
        if not cursor:
            return None
    return None


@router.post("/connectors", dependencies=[Depends(require_internal_token)])
async def register_connector(body: ConnectorRegistration) -> Dict[str, Any]:
    from app.auth import store
    from app.auth.context import use_workspace
    from app.auth.workers import _default_workspace_id
    from app.services import connector_service

    ws = body.workspace_id or _default_workspace_id()
    with use_workspace(ws):
        found = await _existing(body.name)
        if found:
            return {"id": found["id"], "name": found["name"]}
        row = await connector_service.create_connector({"name": body.name, "description": body.description,
                                                        "server": body.server})
        if body.activate:
            try:
                await connector_service.set_activation(row["id"], scope="workspace", active=True)
            except Exception as exc:  # noqa: BLE001 - the connector exists; activation can be redone in the UI
                logger.warning("connector %s registered but not activated: %s", body.name, exc)
    store.audit("connector.registered_by_tool_service", target_type="connector", target_id=row["id"],
                workspace_id=ws, detail={"name": body.name, "server": body.server},
                actor=("service", "tool-service", None))
    return {"id": row["id"], "name": row["name"]}
