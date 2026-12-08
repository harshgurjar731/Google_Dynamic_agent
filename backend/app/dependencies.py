"""The AI client and credentials for the current caller.

A request uses its workspace's own Google credentials, so anything it creates lands
in that workspace's Google Cloud project. Code outside a request uses the platform
client (the Default workspace's credentials: the VM's attached service account or
``GOOGLE_APPLICATION_CREDENTIALS``).

Per-workspace clients are cached by workspace id together with the credential
fingerprint and replaced when the credential changes. ``app.auth`` is imported inside
functions to avoid import cycles.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

PLATFORM = "platform"
CLIENT_TIMEOUT_MS = 120000
CREDENTIALS_MISSING = (
    "Google credentials are not available. Attach a service account to the VM or set "
    "GOOGLE_APPLICATION_CREDENTIALS, and set GOOGLE_CLOUD_PROJECT."
)

_platform_client: Optional[Any] = None
_workspace_clients: Dict[str, Tuple[str, Any]] = {}
_lock = threading.Lock()


class WorkspaceKeyMissing(Exception):
    """The workspace has no usable Google credentials (HTTP 409, code ``workspace_key``)."""

    def __init__(self, message: str = "This workspace has no working Google credentials. Ask a platform admin to check it.") -> None:
        self.message = message
        super().__init__(message)


def _instrument(client: Any) -> Any:
    try:
        from app.observability import tracing

        hook = getattr(tracing, "instrument_client", None)
        if callable(hook):
            return hook(client) or client
    except Exception as exc:  # observability is optional at this layer
        logger.debug("AI client not instrumented: %s", exc)
    return client


def init_provider() -> Any:
    """Build the platform context and the platform AIClient (instrumented for tracing)."""
    global _platform_client
    from app.config import settings
    from app.providers.client import AIClient
    from app.providers.context import platform_context

    try:
        ctx = platform_context()
    except Exception as exc:
        raise ValueError(CREDENTIALS_MISSING) from exc
    if not ctx.project or not (settings.GOOGLE_CLOUD_PROJECT or ctx.project):
        raise ValueError(CREDENTIALS_MISSING)
    _platform_client = _instrument(AIClient(ctx, CLIENT_TIMEOUT_MS))
    return _platform_client


def _workspace_key(ws: str) -> Optional[str]:
    from app.auth import store

    return store.workspace_key(ws)


def current_workspace_credential() -> str:
    """The current workspace's credential text, or the ``"platform"`` sentinel."""
    from app.auth.context import current_workspace_id

    ws = current_workspace_id()
    if not ws:
        return PLATFORM
    key = _workspace_key(ws)
    if not key:
        raise WorkspaceKeyMissing()
    return key


def forget_workspace_client(ws: Optional[str]) -> None:
    """Drop a workspace's cached client, context and SDK clients (after a key rotation)."""
    from app.providers import context as pctx

    with _lock:
        _workspace_clients.pop(ws or "", None)
    try:
        pctx.forget(ws)
    except Exception as exc:
        logger.debug("context eviction for %s: %s", ws, exc)


def get_ai_client() -> Any:
    """The current workspace's AIClient (``Depends(get_ai_client)`` in routes)."""
    from app.auth.context import current_workspace_id
    from app.providers.client import AIClient
    from app.providers.context import context_for_workspace
    from app.providers.google import credentials as gcreds

    if _platform_client is None:
        raise RuntimeError("The AI client is not initialised (init_provider was not called).")
    ws = current_workspace_id()
    if not ws:
        return _platform_client
    key = _workspace_key(ws)
    if not key:
        raise WorkspaceKeyMissing()
    if key == PLATFORM:
        return _platform_client
    fp = gcreds.fingerprint_of(key) or ""
    if fp and fp == getattr(_platform_client, "fingerprint", None):
        return _platform_client
    with _lock:
        hit = _workspace_clients.get(ws)
        if hit is not None and hit[0] == fp:
            return hit[1]
    ctx = context_for_workspace(ws)
    client = _instrument(AIClient(ctx, CLIENT_TIMEOUT_MS))
    with _lock:
        _workspace_clients[ws] = (fp, client)
    return client
