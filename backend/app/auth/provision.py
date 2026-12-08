"""Create the platform's own agents (RAG query optimiser, ontology architect) in every
workspace's agent registry. An agent belongs to the workspace that created it.

The Default workspace is skipped by ``provision_all`` because the boot sequence already
provisions it with the platform credentials. Best effort: failures are logged and
retried on the next start.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)


async def provision_workspace(ws_id: str) -> Dict[str, Any]:
    from app.auth.context import use_workspace

    with use_workspace(ws_id):
        try:
            from app.dependencies import get_ai_client
            from app.rag import ontology_agent, optimizer

            client = await asyncio.to_thread(get_ai_client)
            opt = await optimizer.ensure_system_agent(client)
            arch = await ontology_agent.ensure_agent(client)
            return {"query_optimizer": opt, "ontology_architect": arch}
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not provision the platform agents in workspace %s: %s", ws_id, exc)
            return {"error": str(exc)}


async def provision_all() -> Dict[str, Dict[str, Any]]:
    from app.auth import store

    out: Dict[str, Dict[str, Any]] = {}
    try:
        workspaces = await asyncio.to_thread(store.list_workspaces)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not list workspaces to provision: %s", exc)
        return out
    for ws in workspaces:
        if ws.get("is_default") or ws.get("disabled") or ws.get("key_status") == "invalid":
            continue
        out[ws["id"]] = await provision_workspace(ws["id"])
    return out
