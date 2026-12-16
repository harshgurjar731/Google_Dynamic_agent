"""The Gemini model catalog.

Read live from Vertex AI's model list (``providers.google.models_catalog``, with the
platform credentials), cached in ``backend/model_catalog.json``, used to check every
configured model (deprecated, retired, unknown or lacking a capability) and,
optionally, to switch deprecated single-model settings to their replacement.
Model lists are only flagged, never upgraded automatically.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FETCH_TIMEOUT = 30.0
LOOP_SECONDS = 3600
CAPABILITY_FLAGS = {
    "chat": "completion_chat",
    "function_calling": "function_calling",
    "moderation": "moderation",
    "ocr": "ocr",
    "vision": "vision",
    "reasoning": "reasoning",
}
_lock: Optional[asyncio.Lock] = None


def _path() -> str:
    return os.environ.get("MODEL_CATALOG_PATH") or getattr(settings, "MODEL_CATALOG_PATH", "") or os.path.join(_BACKEND_DIR, "model_catalog.json")


def _empty() -> Dict[str, Any]:
    return {"fetched_at": None, "source": None, "models": [], "error": None}


def _normalise(card: Dict[str, Any]) -> Dict[str, Any]:
    caps = card.get("capabilities") or {}
    return {
        "id": card.get("id"),
        "name": card.get("name") or card.get("id"),
        "description": card.get("description") or "",
        "type": card.get("type") or "base",
        "owned_by": card.get("owned_by") or "google",
        "created": card.get("created"),
        "max_context_length": card.get("max_context_length"),
        "aliases": list(card.get("aliases") or []),
        "deprecation": card.get("deprecation"),
        "deprecation_replacement_model": card.get("deprecation_replacement_model"),
        "default_model_temperature": card.get("default_model_temperature"),
        "capabilities": {k: bool(v) for k, v in caps.items() if isinstance(v, bool)},
    }


def load() -> Dict[str, Any]:
    try:
        with open(_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            base = _empty()
            base.update(data)
            return base
    except FileNotFoundError:
        pass
    except Exception as exc:
        logger.warning("model catalog unreadable: %s", exc)
    return _empty()


def _save(data: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, default=str)
    os.replace(tmp, path)


def index(data: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    data = data or load()
    out: Dict[str, Dict[str, Any]] = {}
    for card in data.get("models") or []:
        if card.get("id"):
            out[card["id"]] = card
        for alias in card.get("aliases") or []:
            out.setdefault(alias, card)
    return out


def _parse_date(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_retired(card: Dict[str, Any]) -> bool:
    """Whether a catalog card's retirement (``deprecation``) date has passed."""
    dep = _parse_date(card.get("deprecation"))
    return dep is not None and dep <= datetime.now(timezone.utc)


def model_status(model: Optional[str], capability: Optional[str] = None, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from app.config import map_model_name

    data = data or load()
    if not data.get("models"):
        return {"status": "unchecked", "model": model, "message": "The model list has not been fetched yet."}
    name = map_model_name(model) if model else model
    card = index(data).get(name or "")
    if card is None:
        return {"status": "unknown", "model": model, "message": f"'{model}' is not in the Vertex AI model list for this project"}
    dep = _parse_date(card.get("deprecation"))
    replacement = card.get("deprecation_replacement_model")
    if dep is not None:
        retired = dep <= datetime.now(timezone.utc)
        status = "retired" if retired else "deprecated"
        msg = f"'{model}' {'was retired' if retired else 'is deprecated and retires'} on {dep.date().isoformat()}"
        if replacement:
            msg += f"; use {replacement}"
        return {"status": status, "model": model, "message": msg, "replacement": replacement, "date": dep.date().isoformat()}
    if capability:
        flag = CAPABILITY_FLAGS.get(capability, capability)
        if not (card.get("capabilities") or {}).get(flag):
            return {"status": "incapable", "model": model, "message": f"'{model}' does not support {capability}", "capability": capability}
    return {"status": "ok", "model": model}


async def fetch() -> List[Dict[str, Any]]:
    from app.providers.context import platform_context
    from app.providers.google import models_catalog

    ctx = platform_context()
    items = await asyncio.wait_for(models_catalog.list_models_async(ctx), timeout=FETCH_TIMEOUT)
    return [_normalise(i) for i in items]


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def refresh() -> Dict[str, Any]:
    async with _get_lock():
        previous = load()
        try:
            models = await fetch()
        except Exception as exc:
            previous["error"] = f"{type(exc).__name__}: {getattr(exc, 'message', None) or exc}"
            previous["error_at"] = datetime.now(timezone.utc).isoformat()
            _save(previous)
            raise
        data = {"fetched_at": datetime.now(timezone.utc).isoformat(), "source": "vertex-ai", "models": models, "error": None}
        _save(data)
    before = {m.get("id") for m in previous.get("models") or []}
    after = {m.get("id") for m in models}
    result = await review(apply=bool(settings.AUTO_UPGRADE_DEPRECATED_MODELS))
    result["added"] = sorted(i for i in after - before if i)
    result["removed"] = sorted(i for i in before - after if i)
    result["fetched_at"] = data["fetched_at"]
    return result


def _capability_for(defn: Any) -> Optional[str]:
    return getattr(defn, "capability", None) or "chat"


async def review(apply: bool = False) -> Dict[str, Any]:
    from app.app_settings.store import get_store

    data = load()
    store = get_store()
    issues: List[Dict[str, Any]] = []
    upgraded: List[Dict[str, Any]] = []
    backend_changes: Dict[str, Any] = {}
    for key, defn in store.defs.items():
        if defn.type not in ("model", "model_list"):
            continue
        value = store.value(key)
        names = value if isinstance(value, list) else [value]
        for name in names:
            if not name or str(name).lower() == "none":
                continue
            st = model_status(name, _capability_for(defn), data)
            if st["status"] in ("ok", "unchecked"):
                continue
            issues.append({"target": "backend", "key": key, "label": defn.label, **st})
            if apply and defn.type == "model" and st["status"] in ("deprecated", "retired") and st.get("replacement"):
                backend_changes[key] = st["replacement"]
                upgraded.append({"target": "backend", "key": key, "from": name, "to": st["replacement"]})
    if backend_changes:
        store.update(backend_changes)
    # Tool Service settings
    try:
        from app.app_settings import tool_service

        ts = await tool_service.get_settings()
        ts_changes: Dict[str, Any] = {}
        for section in ts.get("sections") or []:
            for s in section.get("settings") or []:
                if s.get("type") not in ("model", "model_list"):
                    continue
                value = s.get("value")
                names = value if isinstance(value, list) else [value]
                for name in names:
                    if not name or str(name).lower() == "none":
                        continue
                    st = model_status(name, s.get("capability") or "chat", data)
                    if st["status"] in ("ok", "unchecked"):
                        continue
                    issues.append({"target": "tool_service", "key": s.get("key"), "label": s.get("label"), **st})
                    if apply and s.get("type") == "model" and st["status"] in ("deprecated", "retired") and st.get("replacement"):
                        ts_changes[s["key"]] = st["replacement"]
        if ts_changes:
            try:
                await tool_service.update(ts_changes)
                upgraded.extend({"target": "tool_service", "key": k, "to": v} for k, v in ts_changes.items())
            except Exception as exc:
                logger.warning("Tool Service model upgrade failed: %s", exc)
    except Exception as exc:
        logger.info("Tool Service unreachable during model review: %s", exc)
    return {"issues": issues, "upgraded": upgraded, "checked_at": datetime.now(timezone.utc).isoformat()}


def is_stale() -> bool:
    hours = float(settings.MODEL_CATALOG_REFRESH_HOURS or 0)
    if hours <= 0:
        return False
    fetched = _parse_date(load().get("fetched_at"))
    if fetched is None:
        return True
    return datetime.now(timezone.utc) - fetched > timedelta(hours=hours)


async def refresh_loop() -> None:
    while True:
        if is_stale():
            try:
                await refresh()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("model catalog refresh failed: %s", exc)
        await asyncio.sleep(LOOP_SECONDS)
