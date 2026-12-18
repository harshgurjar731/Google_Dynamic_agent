"""The Settings page API: every configurable value of the backend and the Tool Service,
checked against the Gemini model catalog, plus the small public config the UI reads.
``/settings/public`` is polled and public (the login page needs the theme); it holds no
secrets. One save never leaves the two services half applied: if the Tool Service half
fails, the backend half is rolled back."""
import asyncio
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.app_settings import catalog
from app.app_settings import tool_service as ts_settings
from app.app_settings.store import get_store
from app.config import settings as app_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/settings", tags=["settings"])

_LABEL_WORDS = {"flash-lite": "Flash-Lite", "pro": "Pro", "flash": "Flash", "gemini": "Gemini", "lite": "Lite",
                "preview": "Preview", "exp": "Experimental"}


class UpdateRequest(BaseModel):
    backend: Dict[str, Any] = Field(default_factory=dict)
    tool_service: Dict[str, Any] = Field(default_factory=dict)


class ResetRequest(BaseModel):
    target: Optional[str] = None  # backend | tool_service | None (both)
    section: Optional[str] = None
    keys: Optional[List[str]] = None


def model_label(model_id: str) -> str:
    """``gemini-2.5-pro`` → "Gemini 2.5 Pro", ``gemini-2.5-flash-lite`` → "Gemini 2.5 Flash-Lite"."""
    text = (model_id or "").strip()
    if not text:
        return ""
    if "flash-lite" in text:
        head, _, tail = text.partition("flash-lite")
        parts = [p for p in head.split("-") if p] + ["flash-lite"] + [p for p in tail.split("-") if p]
    else:
        parts = [p for p in text.split("-") if p]
    return " ".join(_LABEL_WORDS.get(p, p.upper() if p.isalpha() and len(p) <= 2 else p) for p in parts)


def _with_status(sections: List[Dict[str, Any]], data: Dict[str, Any]) -> List[Dict[str, Any]]:
    for section in sections or []:
        for s in section.get("settings") or []:
            if s.get("type") != "model":
                continue
            value = s.get("value")
            models = [m.strip() for m in str(value or "").split(",") if m.strip()] if value else []
            s["model_status"] = [catalog.model_status(m, s.get("capability"), data) for m in models]
    return sections


def _catalog_meta(data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data = data or catalog.load()
    return {"fetched_at": data.get("fetched_at"), "source": data.get("source"),
            "model_count": len(data.get("models") or []), "error": data.get("error"),
            "error_at": data.get("error_at"), "refresh_hours": app_settings.MODEL_CATALOG_REFRESH_HOURS}


async def _payload() -> Dict[str, Any]:
    store = get_store()
    data = catalog.load()
    sections = store.export()
    tool = {"reachable": False, "error": None, "url": app_settings.TOOL_SERVICE_URL}
    try:
        remote = await ts_settings.get_settings()
        remote_sections = remote.get("sections") if isinstance(remote, dict) else remote
        sections = sections + list(remote_sections or [])
        tool["reachable"] = True
    except Exception as exc:  # noqa: BLE001
        tool["error"] = str(exc)[:300]
    restart = any(s.get("restart_pending") for sec in sections for s in sec.get("settings") or [])
    return {"sections": _with_status(sections, data), "tool_service": tool, "catalog": _catalog_meta(data),
            "restart_pending": restart}


@router.get("")
async def get_settings() -> Dict[str, Any]:
    return await _payload()


@router.put("")
async def update_settings(body: UpdateRequest) -> Dict[str, Any]:
    store = get_store()
    with store._lock:
        previous = dict(store._overrides)
    try:
        changed_backend = await asyncio.to_thread(store.update, body.backend) if body.backend else []
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    changed_tool: List[str] = []
    if body.tool_service:
        try:
            res = await ts_settings.update(body.tool_service)
            changed_tool = list((res or {}).get("changed") or [])
        except Exception as exc:  # noqa: BLE001 - roll the backend half back
            if changed_backend:
                with store._lock:
                    store._overrides = previous
                    store._save()
                store._apply_live(changed_backend)
            if isinstance(exc, ValueError):
                raise HTTPException(status_code=400, detail=str(exc))
            raise HTTPException(status_code=502, detail=f"Tool Service: {exc}")
    return {"changed": {"backend": changed_backend, "tool_service": changed_tool}, **(await _payload())}


@router.post("/reset")
async def reset_settings(body: ResetRequest) -> Dict[str, Any]:
    store = get_store()
    reset_backend: List[str] = []
    reset_tool: List[str] = []
    if body.target in (None, "backend"):
        reset_backend = await asyncio.to_thread(store.reset, body.keys, body.section, not body.keys and not body.section)
    if body.target in (None, "tool_service"):
        try:
            res = await ts_settings.reset(body.keys, body.section)
            reset_tool = list((res or {}).get("reset") or (res or {}).get("changed") or [])
        except Exception as exc:  # noqa: BLE001
            if body.target == "tool_service":
                raise HTTPException(status_code=502, detail=f"Tool Service: {exc}")
            logger.warning("Tool Service settings not reset: %s", exc)
    return {"reset": {"backend": reset_backend, "tool_service": reset_tool}, **(await _payload())}


@router.get("/models/catalog")
async def models_catalog() -> Dict[str, Any]:
    data = catalog.load()
    return {**_catalog_meta(data), "models": data.get("models") or []}


@router.post("/models/refresh")
async def refresh_models() -> Dict[str, Any]:
    try:
        return await catalog.refresh()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Could not read models from Vertex AI: "
                                                    f"{getattr(exc, 'message', None) or exc}")


@router.post("/models/review")
async def review_models(apply: bool = False) -> Dict[str, Any]:
    return await catalog.review(apply)


@router.get("/public")
async def public_config() -> Dict[str, Any]:
    store = get_store()
    data = catalog.load()
    raw = store.value("AGENT_MODEL_CHOICES") or ""
    # A Settings-page save stores the list itself; .env and the code default are CSV text.
    # (str() of a list gave "['gemini-4-argon'" and similar broken ids.)
    items = raw if isinstance(raw, (list, tuple)) else str(raw).split(",")
    choices = [str(m).strip() for m in items if str(m).strip()]
    cards = catalog.index(data)

    def label(mid: str) -> str:
        card = cards.get(mid)
        return (card or {}).get("name") or model_label(mid)

    models = {
        "default_agent_model": store.value("DEFAULT_AGENT_MODEL"),
        "chat_default_model": store.value("CHAT_DEFAULT_MODEL"),
        "orchestrator_model": store.value("ORCHESTRATOR_MODEL"),
        "large": store.value("AGENT_MODEL_LARGE"),
        "medium": store.value("AGENT_MODEL_MEDIUM"),
        "small": store.value("AGENT_MODEL_SMALL"),
        "moderation_model": store.value("MODERATION_MODEL"),
        "choices": [{"value": m, "label": label(m)} for m in choices],
        "catalog": [{"id": m.get("id"), "name": m.get("name") or m.get("id"),
                     "description": m.get("description") or "", "best_for": m.get("best_for") or "",
                     "kind": m.get("kind") or "chat", "tier": m.get("tier"), "order": m.get("order", 999),
                     "aliases": m.get("aliases") or [],
                     "max_context_length": m.get("max_context_length"), "deprecation": m.get("deprecation"),
                     "replacement": m.get("deprecation_replacement_model"),
                     "retired": catalog.is_retired(m),
                     "capabilities": [k for k, v in (m.get("capabilities") or {}).items() if v]}
                    for m in sorted(data.get("models") or [], key=lambda c: (c.get("order", 999), c.get("id") or ""))],
    }
    ui = {k: store.value(k) for k in store.defs if k.startswith("UI_")}
    return {"models": models, "ui": ui, "catalog": _catalog_meta(data)}
