"""The model list in the platform's model-list shape, from Vertex AI's publisher
model list merged with ``model_capabilities.yaml``.

Used by the Settings page catalog (cached in ``backend/model_catalog.json`` by
``app_settings/catalog.py``), attachment capabilities, health checks and ``llm.py``
(thinking mode). The Vertex list does not include every alias; the YAML's
``aliases`` fill them so a setting like ``large`` validates.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

CAPS_FILE = Path(__file__).with_name("model_capabilities.yaml")
_PREFIXES = ("gemini-", "imagen-", "text-embedding", "gemini-embedding")
LEVEL_ORDER = ("minimal", "low", "medium", "high", "xhigh")
# Publisher-list entries that are not general chat or embedding models (speech, live audio,
# robotics, computer use) or are experiments. A plain generateContent call to them fails with
# "invalid argument", "no answer" or "not found", so they are only offered when the YAML lists
# them on purpose.
_SPECIALISED = ("-tts", "-live", "native-audio", "computer-use", "robotics", "-exp", "learnlm",
                "transcribe", "omni", "customtools")


def _offerable(mid: str) -> bool:
    """Whether a model the publisher list reported (and the YAML does not describe) is offered."""
    m = mid.lower()
    if not m.startswith(_PREFIXES):
        return False
    if any(tag in m for tag in _SPECIALISED):
        return False
    # Undescribed previews come and go without notice (and were the "not found" ones).
    return "preview" not in m


def _generates_images(mid: str, caps: Dict[str, Any]) -> bool:
    # "Nano Banana" is Google's name for its Gemini image models; their ids carry no "-image".
    return bool(caps.get("image_generation")) or mid.startswith("imagen") or "-image" in mid or "nano-banana" in mid


def kind_of(mid: str, caps: Dict[str, Any]) -> str:
    """``chat`` | ``image`` | ``embedding`` | ``other``: what a setting may use the model for."""
    if caps.get("kind"):
        return str(caps["kind"])
    if caps.get("embedding") or mid.startswith(("text-embedding", "gemini-embedding")):
        return "embedding"
    if _generates_images(mid, caps):
        return "image"
    if "-tts" in mid:
        return "other"
    return "chat"


@functools.lru_cache(maxsize=1)
def _table() -> Dict[str, Dict[str, Any]]:
    try:
        data = yaml.safe_load(CAPS_FILE.read_text(encoding="utf-8")) or {}
        return dict(data.get("models") or {})
    except Exception as exc:
        logger.warning("model_capabilities.yaml could not be read: %s", exc)
        return {}


def reload() -> None:
    _table.cache_clear()


def _bare(model: Optional[str]) -> str:
    m = (model or "").strip()
    if "/" in m:
        m = m.rsplit("/", 1)[-1]
    return m


def capabilities(model: Optional[str]) -> Dict[str, Any]:
    """The YAML entry for a model id (or an alias listed under ``aliases``); {} when unknown."""
    m = _bare(model)
    table = _table()
    if m in table:
        return dict(table[m])
    for mid, entry in table.items():
        if m in (entry.get("aliases") or []):
            return dict(entry, id=mid)
    return {}


def thinking_mode(model: Optional[str]) -> str:
    """``budget`` | ``level`` | ``none``; unknown Gemini 3+/4 ids default to ``level``."""
    caps = capabilities(model)
    if caps.get("thinking"):
        return str(caps["thinking"])
    m = _bare(model)
    if m.startswith("gemini-2"):
        return "budget"
    if m.startswith("gemini-") and "image" not in m and "embedding" not in m:
        return "level"
    return "none"


def min_thinking_budget(model: Optional[str]) -> int:
    return int(capabilities(model).get("thinking_min") or 0) if thinking_mode(model) == "budget" else 0


def thinking_levels(model: Optional[str]) -> List[str]:
    levels = capabilities(model).get("levels")
    if levels:
        return [str(x) for x in levels]
    return ["low", "high"]


def level_for_effort(model: Optional[str], effort: Optional[str]) -> Optional[str]:
    """reasoning_effort -> the nearest thinking level the model accepts."""
    if not effort or effort == "omit":
        return None
    levels = thinking_levels(model)
    if effort == "none":
        return levels[0]
    if effort in levels:
        return effort
    want = LEVEL_ORDER.index(effort) if effort in LEVEL_ORDER else LEVEL_ORDER.index("medium")
    best = min(levels, key=lambda lv: abs((LEVEL_ORDER.index(lv) if lv in LEVEL_ORDER else 2) - want))
    return best


def _order(mid: str) -> int:
    """Position in the YAML (best first inside each kind); undescribed models go last."""
    keys = list(_table())
    return keys.index(mid) if mid in keys else len(keys)


def _item(mid: str, caps: Dict[str, Any], remote: Any = None) -> Dict[str, Any]:
    kind = kind_of(mid, caps)
    chat = kind == "chat"
    created = int(time.time())
    released = caps.get("released")
    if released:
        try:
            created = int(time.mktime(time.strptime(str(released), "%Y-%m-%d")))
        except ValueError:
            pass
    remote_name = getattr(remote, "display_name", None) if remote is not None else None
    remote_desc = getattr(remote, "description", None) if remote is not None else None
    return {
        "id": mid,
        "object": "model",
        "created": created,
        "owned_by": "google",
        "name": caps.get("label") or remote_name or mid,
        # Google's own wording in the YAML wins: the publisher list often has none.
        "description": " ".join(str(caps.get("description") or remote_desc or "").split()),
        "best_for": caps.get("best_for") or "",
        "kind": kind,
        "tier": caps.get("tier"),
        "order": _order(mid),
        "max_context_length": int(caps.get("context") or getattr(remote, "input_token_limit", 0) or 0),
        "aliases": list(caps.get("aliases") or []),
        "deprecation": caps.get("deprecation"),
        "deprecation_replacement_model": caps.get("replacement"),
        "default_model_temperature": 1.0 if chat else None,
        "type": "base",
        "capabilities": {
            "completion_chat": chat,
            "completion_fim": False,
            "function_calling": chat and bool(caps.get("function_calling", True)),
            "fine_tuning": False,
            "vision": bool(caps.get("vision", False)),
            "classification": False,
            "ocr": chat and bool(caps.get("document", False)),
            "audio": bool(caps.get("audio", False)),
            "document": bool(caps.get("document", False)),
            "json_schema": chat and bool(caps.get("json_schema", True)),
            "reasoning": chat and bool(caps.get("reasoning", False)),
            "embedding": kind == "embedding",
            "image_generation": kind == "image",
        },
    }


def _list_sync(ctx: Any, first_page_only: bool = False, timeout_ms: Optional[int] = None) -> List[Dict[str, Any]]:
    from google.genai import types

    from app.providers.google import clients

    client = clients.genai_catalog(ctx)
    cfg: Dict[str, Any] = {"query_base": True, "page_size": 100}
    if timeout_ms:
        cfg["http_options"] = types.HttpOptions(timeout=timeout_ms)
    pager = client.models.list(config=cfg)
    seen: Dict[str, Dict[str, Any]] = {}
    table = _table()
    count = 0
    for m in pager:
        count += 1
        mid = _bare(getattr(m, "name", ""))
        if mid in table or _offerable(mid):
            seen[mid] = _item(mid, capabilities(mid), m)
        if first_page_only and count >= 100:
            break
    # Models in the YAML the list did not report (aliases, retired entries) are still
    # listed so settings validate and the UI can show their state.
    for mid, caps in table.items():
        seen.setdefault(mid, _item(mid, caps))
    return sorted(seen.values(), key=lambda x: (x["order"], x["id"]))


async def list_models_async(ctx: Any) -> List[Dict[str, Any]]:
    from app.providers.errors import from_google_exception

    try:
        return await asyncio.to_thread(_list_sync, ctx)
    except Exception as exc:
        raise from_google_exception(exc) from exc


def list_models(ctx: Any) -> List[Dict[str, Any]]:
    from app.providers.errors import from_google_exception

    try:
        return _list_sync(ctx)
    except Exception as exc:
        raise from_google_exception(exc) from exc


def retrieve(ctx: Any, model_id: str) -> Dict[str, Any]:
    caps = capabilities(model_id)
    if caps:
        return _item(caps.get("id") or _bare(model_id), caps)
    for item in list_models(ctx):
        if item["id"] == _bare(model_id):
            return item
    from app.providers.errors import NotFound

    raise NotFound(message=f"Model {model_id} was not found")


def ping(ctx: Any) -> bool:
    """Health: first page only, 6 s."""
    _list_sync(ctx, first_page_only=True, timeout_ms=6000)
    return True
