"""The single place that reads which workflows are registered (``workflow_registry``
through ``providers.temporal.registry``).

The listing is cursor-paged (50 a page, oldest first). Code that reads only the
first page misses every workflow past the fiftieth, the newest of all, so publish
would wait for a registration that already happened; every caller pages through
``list_remote_workflows``.

Workspace: the current request's workspace unless the caller passes one; the
platform sentinel (``"platform"``, what cleanup passes) reads every workspace.
Both functions are sync; async callers wrap them in ``asyncio.to_thread``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PAGE_SIZE = 50
MAX_PAGES = 200  # guard against a cursor that never ends (10,000 workflows)
PLATFORM = "platform"


def _workspace(workspace: Optional[str]) -> Optional[str]:
    if workspace == PLATFORM:
        return None  # every workspace
    if workspace:
        return workspace
    from app.auth.context import current_workspace_id

    return current_workspace_id()


def list_remote_workflows(workspace: Optional[str] = None, timeout: float = 8.0, cursor: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every registered workflow (all pages), oldest first.

    Raises when a page cannot be read, so callers can tell "none" from "could not ask".
    ``timeout`` is kept for the callers' signature; the registry is a local table.
    """
    from app.providers.temporal import registry

    ws = _workspace(workspace)
    out: List[Dict[str, Any]] = []
    seen = set()
    for _ in range(MAX_PAGES):
        page = registry.list(ws, cursor=cursor, limit=PAGE_SIZE)
        items = page.get("items") or []
        out.extend(items)
        nxt = page.get("next_cursor")
        if not items or not nxt or nxt in seen:
            break
        seen.add(nxt)
        cursor = nxt
    else:
        logger.warning("workflow listing stopped after %d pages", MAX_PAGES)
    return out


def find_remote_workflow(workflow_name: str, workspace: Optional[str] = None, timeout: float = 8.0) -> Optional[Dict[str, Any]]:
    """One workflow by name, or None. Never raises."""
    from app.providers.temporal import registry

    ws = _workspace(workspace)
    try:
        rec = registry.get_by_name(ws, workflow_name)
        if isinstance(rec, dict) and isinstance(rec.get("workflow"), dict):
            rec = rec["workflow"]
        if rec and rec.get("name") == workflow_name and rec.get("id"):
            return rec
        if rec is None and ws is not None:
            return None  # the by-name lookup answered: not registered here
    except Exception as exc:
        logger.info("by-name workflow lookup for %s failed (%s); scanning the listing", workflow_name, exc)
    try:
        for rec in list_remote_workflows(workspace, timeout):
            if rec.get("name") == workflow_name and rec.get("id"):
                return rec
    except Exception as exc:
        logger.warning("workflow listing failed while looking for %s: %s", workflow_name, exc)
    return None


def get_remote_workflow(name: str, workspace: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Alias kept for callers that use the REPLACE block's name."""
    return find_remote_workflow(name, workspace)
