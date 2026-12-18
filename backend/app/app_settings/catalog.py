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
# A setting's ``capability`` (what the model is used for) -> the catalog card flag it needs.
CAPABILITY_FLAGS = {
    "chat": "completion_chat",
    "function_calling": "function_calling",
    "json": "json_schema",
    "moderation": "completion_chat",
    "ocr": "ocr",
    "document": "document",
    "vision": "vision",
    "reasoning": "reasoning",
    "embedding": "embedding",
    "image_generation": "image_generation",
}
CAPABILITY_LABELS = {
    "chat": "text chat",
    "function_calling": "tool calling",
    "json": "structured JSON output",
    "moderation": "text classification",
    "ocr": "reading PDFs and scans",
    "document": "reading documents",
    "vision": "images as input",
    "reasoning": "thinking",
    "embedding": "embeddings",
    "image_generation": "image generation",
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
        "best_for": card.get("best_for") or "",
        "kind": card.get("kind") or "chat",
        "tier": card.get("tier"),
        "order": card.get("order", 999),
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


def _enrich(data: Dict[str, Any]) -> Dict[str, Any]:
    """Re-apply ``model_capabilities.yaml`` to a cached list, so a list fetched by an older
    build (or before the YAML was edited) still shows current names, descriptions, kinds and
    lifecycle without a refresh. Models the YAML does not describe keep their cached card."""
    models = data.get("models") or []
    if not models:
        return data
    try:
        from app.providers.google import models_catalog as mc
    except Exception:  # pragma: no cover - provider package unavailable
        return data
    out: Dict[str, Dict[str, Any]] = {}
    for card in models:
        mid = card.get("id")
        if not mid:
            continue
        caps = mc.capabilities(mid)
        if caps and caps.get("id", mid) == mid:
            fresh = _normalise(mc._item(mid, caps))
            fresh["max_context_length"] = fresh.get("max_context_length") or card.get("max_context_length")
            out[mid] = fresh
        else:
            kind = mc.kind_of(mid, {})
            out[mid] = _normalise({**card, "kind": card.get("kind") or kind, "name": card.get("name") or mid})
    for mid, caps in mc._table().items():
        out.setdefault(mid, _normalise(mc._item(mid, caps)))
    data["models"] = sorted(out.values(), key=lambda c: (c.get("order", 999), c.get("id") or ""))
    return data


def load() -> Dict[str, Any]:
    try:
        with open(_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            base = _empty()
            base.update(data)
            return _enrich(base)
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


def bare(model: Optional[str]) -> str:
    """``publishers/google/models/x`` and ``projects/.../models/x`` -> ``x``."""
    m = str(model or "").strip()
    return m.rsplit("/", 1)[-1] if "/" in m else m


def supports(card: Dict[str, Any], capability: Optional[str]) -> bool:
    if not capability:
        return True
    flag = CAPABILITY_FLAGS.get(capability, capability)
    return bool((card.get("capabilities") or {}).get(flag))


def model_status(model: Optional[str], capability: Optional[str] = None, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from app.config import map_model_name

    data = data or load()
    if not data.get("models"):
        return {"status": "unchecked", "model": model, "message": "The model list has not been fetched yet."}
    name = map_model_name(bare(model)) if model else model
    card = index(data).get(name or "")
    if card is None:
        return {"status": "unknown", "model": model, "message": f"'{model}' is not in the Vertex AI model list for this project"}
    dep = _parse_date(card.get("deprecation"))
    replacement = card.get("deprecation_replacement_model")
    retired = dep is not None and dep <= datetime.now(timezone.utc)
    # A model that cannot do the job is the bigger problem than a future retirement date.
    if not retired and capability and not supports(card, capability):
        need = CAPABILITY_LABELS.get(capability, capability)
        what = {"image": "an image-generation model", "embedding": "an embedding model"}.get(card.get("kind") or "")
        return {"status": "incapable", "model": model, "capability": capability,
                "message": f"'{model}' cannot do {need}" + (f" (it is {what})" if what else "")}
    if dep is not None:
        status = "retired" if retired else "deprecated"
        msg = f"'{model}' {'was retired' if retired else 'is deprecated and retires'} on {dep.date().isoformat()}"
        if replacement:
            msg += f"; use {replacement}"
        return {"status": status, "model": model, "message": msg, "replacement": replacement, "date": dep.date().isoformat()}
    return {"status": "ok", "model": model}


def suggest(capability: Optional[str], default: Any = None, data: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The model to switch a setting to: its own default when that still answers and fits,
    else the first catalog model that fits (the catalog is best-first), passing over models
    that retire within a year. Previews are never suggested. Undescribed models (order past
    the table) come last, so a tested model wins over one Vertex merely reports."""
    data = data or load()
    if default and str(default).lower() != "none" and model_status(str(default), capability, data)["status"] in ("ok", "deprecated"):
        return str(default)
    soon = datetime.now(timezone.utc) + timedelta(days=365)

    def retires_soon(card: Dict[str, Any]) -> bool:
        dep = _parse_date(card.get("deprecation"))
        return dep is not None and dep <= soon

    fitting = [c for c in data.get("models") or []
               if supports(c, capability) and not is_retired(c) and "preview" not in str(c.get("id") or "")]
    fitting.sort(key=lambda c: (retires_soon(c), c.get("order", 999), c.get("id") or ""))
    return fitting[0].get("id") if fitting else None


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


def _with_suggestion(st: Dict[str, Any], capability: Optional[str], default: Any, data: Dict[str, Any]) -> Dict[str, Any]:
    """Unknown or unsuitable models (and deprecated ones Google names no successor for)
    get a fitting model to switch to, so the review can fix every issue it finds."""
    if st.get("replacement"):
        return st
    pick = suggest(capability, default, data)
    if not pick or pick == st.get("model"):
        return st
    msg = st.get("message") or st["status"]
    return {**st, "replacement": pick, "suggested": True, "message": f"{msg}; suggested: {pick}"}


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
            st = _with_suggestion(st, _capability_for(defn), store._builtin.get(key, defn.default), data)
            issues.append({"target": "backend", "key": key, "label": defn.label, **st})
            if apply and defn.type == "model" and st["status"] in ("deprecated", "retired") and st.get("replacement") and not st.get("suggested"):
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
                    st = _with_suggestion(st, s.get("capability") or "chat", s.get("default"), data)
                    issues.append({"target": "tool_service", "key": s.get("key"), "label": s.get("label"), **st})
                    if apply and s.get("type") == "model" and st["status"] in ("deprecated", "retired") and st.get("replacement") and not st.get("suggested"):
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
