"""Client for the Tool Service's own settings endpoints (the Tool Service owns and
persists those settings; the backend's Settings page shows and edits them)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from app.config import settings

TIMEOUT = httpx.Timeout(10.0, connect=3.0)


def _base() -> str:
    return settings.TOOL_SERVICE_URL.rstrip("/")


def _raise_for(resp: httpx.Response) -> None:
    if resp.status_code >= 400:
        detail = None
        try:
            body = resp.json()
            detail = body.get("detail") if isinstance(body, dict) else None
        except ValueError:
            detail = None
        if isinstance(detail, (list, dict)):
            detail = str(detail)
        raise ValueError(detail or f"Tool Service returned {resp.status_code}")


async def get_settings() -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.get(f"{_base()}/settings")
    _raise_for(resp)
    return resp.json()


async def update(values: Dict[str, Any]) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.put(f"{_base()}/settings", json={"values": values})
    _raise_for(resp)
    return resp.json()


async def reset(keys: Optional[List[str]] = None, section: Optional[str] = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {}
    if keys:
        body["keys"] = list(keys)
    if section:
        body["section"] = section
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.post(f"{_base()}/settings/reset", json=body)
    _raise_for(resp)
    return resp.json()
