"""``GET /api/status``: whether the platform is up, as the signed-in caller sees it in
their workspace — plain language, no internals. An admin has no workspace, so for an
admin no worker check is included."""
from typing import Any, Dict

from fastapi import APIRouter

from app import health
from app.auth.context import current_principal

router = APIRouter(tags=["status"])


@router.get("/status")
async def system_status() -> Dict[str, Any]:
    principal = current_principal()
    return await health.user_status(getattr(principal, "workspace_id", None) if principal else None)
