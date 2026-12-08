"""The Tool Service settings API, read and changed by the backend's Settings page.

No authentication: the backend gates the Settings page and this service trusts
its network.
"""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.runtime_settings import get_store

router = APIRouter(prefix="/settings", tags=["settings"])


class UpdateRequest(BaseModel):
    values: Dict[str, Any] = Field(default_factory=dict)


class ResetRequest(BaseModel):
    section: Optional[str] = None
    keys: Optional[List[str]] = None


@router.get("")
def read_settings() -> Any:
    return get_store().export()


@router.put("")
def update_settings(body: UpdateRequest) -> Dict[str, Any]:
    store = get_store()
    try:
        changed = store.update(body.values)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"changed": changed, "settings": store.export()}


@router.post("/reset")
def reset_settings(body: ResetRequest) -> Dict[str, Any]:
    store = get_store()
    reset = store.reset(keys=body.keys, section=body.section)
    return {"reset": reset, "settings": store.export()}
