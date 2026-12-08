"""Matches prerequisite items against the vault, the Tool Service environment, the
registered connectors and the database connections, and settles the certain ones
without asking. Also defines how items settle when nobody can be asked.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, Iterable, List, Optional

from app.build_prereqs.models import PrereqItem

logger = logging.getLogger(__name__)

CERTAIN_SCORE = 0.8
_STOP = {"api", "the", "a", "an", "of", "for", "and", "mcp", "server", "connector", "db", "database", "integration",
         "app", "system"}
_INFO_SKIP = "Not provided; make a clearly stated, conservative assumption."


# --------------------------------------------------------------------------- vault
async def attach_candidates(items: Iterable[PrereqItem]) -> None:
    from app.vault import store as vault

    def work() -> None:
        for i in items:
            if not i.in_vault:
                continue
            try:
                i.candidates = vault.candidates(i.name, i.service, i.label, i.secret_kind)
            except Exception as exc:  # noqa: BLE001
                logger.debug("vault candidates for %s failed: %s", i.name, exc)
                i.candidates = []

    await asyncio.to_thread(work)


def _certain(item: PrereqItem) -> Optional[Dict[str, Any]]:
    usable = [c for c in item.candidates or [] if c.get("usable")]
    exact = [c for c in usable if float(c.get("score") or 0) >= 1.0]
    if exact:
        return exact[0]
    strong = [c for c in usable if float(c.get("score") or 0) >= CERTAIN_SCORE]
    return strong[0] if len(strong) == 1 else None


def settle_vault(item: PrereqItem, secret_id: Optional[str], secret_name: str, auto: bool = False) -> None:
    item.status = "vault"
    item.secret_id = secret_id
    item.secret_name = secret_name
    item.name = secret_name or item.name  # code reads the entry by its vault name
    item.auto = auto
    item.instruction = ""


async def auto_resolve(items: List[PrereqItem], use_vault: bool = True, env_fallback: bool = True) -> None:
    pending = [i for i in items if i.in_vault and not i.settled]
    if use_vault:
        for i in pending:
            hit = _certain(i)
            if hit:
                settle_vault(i, hit.get("id"), hit.get("name") or i.name, auto=True)
    rest = [i for i in pending if not i.settled]
    if not (env_fallback and rest):
        return
    try:
        from app.services.tool_resolver import tool_resolver

        status = await tool_resolver.secrets_status([i.name for i in rest]) or {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("secrets status unavailable: %s", exc)
        return
    entries = status.get("secrets", status) if isinstance(status, dict) else {}
    for i in rest:
        s = entries.get(i.name) if isinstance(entries, dict) else None
        if isinstance(s, dict) and s.get("allowed") and s.get("set"):
            i.status = "environment"
            i.auto = True


def settle_unattended(items: List[PrereqItem]) -> None:
    for i in items:
        if i.settled:
            continue
        if i.category == "integration":
            hit = _certain_connector(i)
            if hit:
                settle_connector(i, hit["id"], hit.get("name") or "", auto=True)
            else:
                i.status = "code"
                i.connector_id = i.connector_name = ""
                i.auto = True
        elif i.category == "database":
            i.status = "deferred"
            i.auto = True
    cascade(items)
    for i in items:
        if i.settled:
            continue
        if i.in_vault:
            i.status = "deferred"
        elif i.category == "information":
            if i.default:
                i.status = "answered"
                i.value = i.default
            else:
                i.status = "skipped"
                i.instruction = _INFO_SKIP
        i.auto = True


# --------------------------------------------------------------------------- integrations and databases
def _words(text: Any) -> set:
    return {w for w in re.split(r"[^a-z0-9]+", str(text or "").lower()) if len(w) > 1 and w not in _STOP}


def _score(want: set, have: set) -> float:
    if not want:
        return 0.0
    return round(len(want & have) / len(want), 2)


async def list_connectors() -> List[Dict[str, Any]]:
    """Active connectors with an id, minus document libraries and the like; ``[]`` on any failure."""
    try:
        from app.services import connector_service

        listing = await connector_service.list_connectors()
        skip = getattr(connector_service, "_TOOL_EQUIVALENT_CONNECTORS", set())
        return [c for c in (listing or {}).get("items") or []
                if c.get("id") and c.get("active", True) and c.get("name") not in skip]
    except Exception as exc:  # noqa: BLE001
        logger.info("connectors unavailable for the prerequisite check: %s", exc)
        return []


def _attach_connectors(item: PrereqItem, connectors: List[Dict[str, Any]]) -> None:
    ids = {c["id"] for c in connectors}
    if item.connector_id and item.connector_id not in ids:
        item.connector_id = ""
    want = _words(item.service) | _words(item.label)
    out = []
    for c in connectors:
        if c["id"] == item.connector_id:
            score = 1.0
        else:
            have = _words(c.get("name")) | _words(c.get("title")) | _words(c.get("description"))
            score = _score(want, have)
        if score < 0.5:
            continue
        out.append({"id": c["id"], "name": c.get("title") or c.get("name") or "", "description":
                    (c.get("description") or "")[:240], "authenticated": bool(c.get("is_authenticated")),
                    "match": score})
    out.sort(key=lambda c: (-c["match"], not c["authenticated"], c["name"].lower()))
    item.connectors = out[:5]


def _attach_connections(item: PrereqItem, connections: List[Dict[str, Any]]) -> None:
    target = item.connection_name or item.name
    want = _words(item.label) | _words(item.name)
    tables = {t.lower() for t in item.tables or []}
    out = []
    for c in connections:
        if c.get("name") == target:
            score = 1.0
        else:
            have = (_words(c.get("name")) | _words(c.get("label")) | _words(c.get("database"))
                    | _words(c.get("description")))
            score = _score(want, have)
            if tables:
                theirs = {t.lower() for t in c.get("tables") or []}
                score = max(score, round(len(tables & theirs) / len(tables), 2))
        if score < 0.4:
            continue
        out.append({"id": c.get("id"), "name": c.get("name"), "label": c.get("label") or c.get("name"),
                    "engine": c.get("engine"), "access": c.get("access"), "status": c.get("status"),
                    "match": score})
    out.sort(key=lambda c: (-c["match"], c.get("status") != "ok", str(c.get("name") or "")))
    item.connections = out[:5]


async def attach_integration_candidates(items: List[PrereqItem], connectors: List[Dict[str, Any]]) -> None:
    for i in items:
        if i.category == "integration":
            _attach_connectors(i, connectors or [])
    dbs = [i for i in items if i.category == "database"]
    if not dbs:
        return
    try:
        from app.db_connections import store as db_store

        connections = await asyncio.to_thread(db_store.catalogue)
        by_name = {c["name"]: c for c in await asyncio.to_thread(db_store.list_connections)}
        for c in connections:
            c.setdefault("id", (by_name.get(c["name"]) or {}).get("id"))
            c.setdefault("description", (by_name.get(c["name"]) or {}).get("description"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("database connections unavailable: %s", exc)
        connections = []
    for i in dbs:
        _attach_connections(i, connections)


def _certain_connector(item: PrereqItem) -> Optional[Dict[str, Any]]:
    auth = [c for c in item.connectors or [] if c.get("authenticated")]
    exact = [c for c in auth if c.get("match", 0) >= 1.0]
    if exact:
        return exact[0]
    strong = [c for c in auth if c.get("match", 0) >= CERTAIN_SCORE]
    return strong[0] if len(strong) == 1 else None


def settle_connector(item: PrereqItem, connector_id: str, name: str = "", auto: bool = False) -> None:
    item.status = "connector"
    item.connector_id = connector_id
    item.connector_name = name or next((c.get("name") for c in item.connectors if c.get("id") == connector_id), "")
    item.auto = auto


def settle_database(item: PrereqItem, connection_id: Any, name: str, auto: bool = False) -> None:
    item.status = "database"
    item.connection_id = str(connection_id or "")
    item.connection_name = name
    item.name = name  # steps and tools address the database by its connection name
    item.auto = auto


def auto_resolve_integrations(items: List[PrereqItem], step_connectors: Optional[Dict[str, str]] = None) -> None:
    routed = step_connectors or {}
    for i in items:
        if i.settled:
            continue
        if i.category == "integration" and i.used_by:
            ids = {routed.get(s) for s in i.used_by}
            if len(ids) == 1 and None not in ids:
                cid = ids.pop()
                hit = next((c for c in i.connectors if c.get("id") == cid and c.get("authenticated")), None)
                if hit:
                    settle_connector(i, cid, hit.get("name") or "", auto=True)
        elif i.category == "database":
            hit = next((c for c in i.connections if c.get("match", 0) >= 1.0 and c.get("status") == "ok"), None)
            if hit:
                settle_database(i, hit.get("id"), hit.get("name") or i.name, auto=True)
    cascade(items)


def cascade(items: List[PrereqItem]) -> None:
    """Linked credentials follow their integration's choice."""
    parents = {i.key: i for i in items if i.category == "integration"}
    for i in items:
        parent = parents.get(i.integration) if i.integration else None
        if parent is None:
            continue
        if parent.status in ("connector", "skipped"):
            if i.status in ("pending", "deferred"):
                i.status = "not_needed"
        elif i.status == "not_needed":
            i.status = "pending"
            i.auto = False
