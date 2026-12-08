"""Which Google project and credentials a call must use.

Resolved per request, worker or job: request -> auth middleware sets the workspace
contextvar -> adapter calls ``current_context()`` -> cache hit or build. Credentials
objects are thread-safe for token refresh; one is shared per context (refreshing a
token per call would add ~200 ms). The worker child has no HTTP request: it sets
``APP_WORKSPACE_ID`` in its environment and ``current_context()`` falls back to it.
"""
from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Any, Optional, Tuple

from app.config import settings

logger = logging.getLogger(__name__)

PLATFORM = "platform"


@dataclass(frozen=True)
class ProviderContext:
    workspace_id: Optional[str]
    project: str
    location: str
    genai_location: str
    rag_location: str
    credentials: Any
    fingerprint: str
    bucket: str
    docai_layout_processor: str = ""
    docai_ocr_processor: str = ""
    model_armor_template: str = ""

    @property
    def ws8(self) -> str:
        return (self.workspace_id or "platform")[:8]


_cache: "OrderedDict[Tuple[Optional[str], str], ProviderContext]" = OrderedDict()
_lock = threading.Lock()
_platform: Optional[ProviderContext] = None
_MAX = 64


def _platform_bucket(project: str) -> str:
    return settings.GCS_BUCKET or (f"{project}-mdat" if project else "")


def platform_context(workspace_id: Optional[str] = None) -> ProviderContext:
    """Built once from ADC (or GOOGLE_APPLICATION_CREDENTIALS) and GOOGLE_CLOUD_PROJECT."""
    global _platform
    from app.providers.errors import AuthError
    from app.providers.google import credentials as gcreds

    with _lock:
        base = _platform
    if base is None:
        try:
            creds, adc_project = gcreds.load_platform_credentials()
        except Exception as exc:
            raise AuthError(message="Google credentials are not available") from exc
        project = settings.GOOGLE_CLOUD_PROJECT or adc_project or ""
        base = ProviderContext(
            workspace_id=None,
            project=project,
            location=settings.GOOGLE_CLOUD_LOCATION,
            genai_location=settings.GOOGLE_GENAI_LOCATION,
            rag_location=settings.RAG_LOCATION or settings.GOOGLE_CLOUD_LOCATION,
            credentials=creds,
            fingerprint=gcreds.platform_fingerprint(),
            bucket=_platform_bucket(project),
            docai_layout_processor=settings.DOCAI_LAYOUT_PROCESSOR_ID,
            docai_ocr_processor=settings.DOCAI_OCR_PROCESSOR_ID,
            model_armor_template=settings.MODEL_ARMOR_TEMPLATE,
        )
        with _lock:
            _platform = base
    if workspace_id:
        return replace(base, workspace_id=workspace_id)
    return base


def _workspace_overrides(ws_id: str) -> dict:
    """Optional per-workspace settings (bucket, processors, template)."""
    try:
        from app.auth import store

        getter = getattr(store, "workspace_provider_settings", None)
        if callable(getter):
            return getter(ws_id) or {}
    except Exception as exc:  # pragma: no cover - store unavailable
        logger.debug("workspace provider settings unavailable: %s", exc)
    return {}


def context_for_workspace(ws_id: str) -> ProviderContext:
    from app.providers.google import credentials as gcreds

    from app.auth import store

    text = store.workspace_key(ws_id)
    if not text:
        from app.dependencies import WorkspaceKeyMissing

        raise WorkspaceKeyMissing()
    if text == PLATFORM:
        return platform_context(ws_id)
    fp = gcreds.fingerprint_of(text) or ""
    key = (ws_id, fp)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    try:
        creds, project, fp = gcreds.from_text(text)
    except ValueError:
        from app.dependencies import WorkspaceKeyMissing

        raise WorkspaceKeyMissing()
    o = _workspace_overrides(ws_id)
    ctx = ProviderContext(
        workspace_id=ws_id,
        project=project,
        location=o.get("location") or settings.GOOGLE_CLOUD_LOCATION,
        genai_location=o.get("genai_location") or settings.GOOGLE_GENAI_LOCATION,
        rag_location=o.get("rag_location") or settings.RAG_LOCATION or settings.GOOGLE_CLOUD_LOCATION,
        credentials=creds,
        fingerprint=fp,
        bucket=o.get("gcs_bucket") or f"{project}-mdat",
        docai_layout_processor=o.get("docai_layout_processor_id") or "",
        docai_ocr_processor=o.get("docai_ocr_processor_id") or "",
        model_armor_template=o.get("model_armor_template") or "",
    )
    with _lock:
        _cache[key] = ctx
        while len(_cache) > _MAX:
            _cache.popitem(last=False)
    return ctx


def current_context() -> ProviderContext:
    from app.auth.context import current_workspace_id

    ws = current_workspace_id() or os.getenv("APP_WORKSPACE_ID") or None
    if not ws:
        return platform_context()
    return context_for_workspace(ws)


def forget(ws_id: Optional[str]) -> None:
    """Evict a workspace's cached contexts (and their SDK clients)."""
    from app.providers.google import clients

    with _lock:
        keys = [k for k in _cache if k[0] == ws_id]
        fps = [_cache[k].fingerprint for k in keys]
        for k in keys:
            _cache.pop(k, None)
    for fp in fps:
        clients.evict(fp)


def reset() -> None:
    """Tests: forget everything, including the platform context."""
    global _platform
    with _lock:
        _cache.clear()
        _platform = None
