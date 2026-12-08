"""Settings → Cleanup: delete what the project has accumulated, by area or everything at
once, returning the platform to a fresh install's starting point. A destructive admin
action; wiping the vault counts as a vault write, so it needs the vault token."""
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import cleanup
from app.vault.guard import require_admin

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/settings/cleanup", tags=["cleanup"])

CONFIRM_PHRASE = "DELETE"


class CleanupRequest(BaseModel):
    targets: List[str] = Field(default_factory=list)
    everything: bool = False
    confirm: str = ""


@router.get("")
async def cleanup_preview() -> Dict[str, Any]:
    return {**(await cleanup.preview()), "confirm_phrase": CONFIRM_PHRASE}


@router.post("")
async def run_cleanup(body: CleanupRequest, x_vault_token: Optional[str] = Header(default=None)) -> Any:
    from app.cleanup.targets import busy

    if body.confirm != CONFIRM_PHRASE:
        raise HTTPException(status_code=400, detail=f'Type "{CONFIRM_PHRASE}" to confirm the cleanup.')
    targets = [t.id for t in cleanup.TARGETS] if body.everything else list(body.targets)
    if not targets:
        raise HTTPException(status_code=400, detail="Choose at least one thing to delete.")
    if "vault" in targets:
        require_admin(x_vault_token)
    running = busy()
    if running:
        return JSONResponse(status_code=409, content={
            "message": f"{len(running)} run(s) are still in progress. Wait for them to finish or stop them, "
                       f"then clean up.", "running": running})
    logger.warning("Cleanup requested: %s", ", ".join(targets))
    try:
        return await cleanup.run(targets)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
