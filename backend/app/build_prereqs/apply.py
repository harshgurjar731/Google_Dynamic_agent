"""Applies the user's integration and database answers to the build, so later layers
need not rediscover them.

- A connector chosen for an integration turns its activity steps into connector steps
  (the connector and its tool list join the inventory).
- Code chosen for an integration turns its connector steps into activities.
- A database turns its activity steps into database-query steps
  (``metadata['database_steps']``, read by the DatabaseQueryLayer). A database that is
  not connected yet makes them agents with the database tools.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.build_prereqs import guidance

logger = logging.getLogger(__name__)

DATABASE_STEPS_KEY = "database_steps"


def _enabled() -> bool:
    from app.config import settings

    return bool(getattr(settings, "PREREQ_ASK_INTEGRATIONS", True))


def _db_tool_keys() -> tuple:
    from app.db_connections import tools as db_tools

    return tuple(db_tools.TOOL_KEYS)


def _capabilities(ctx: Any) -> List[Any]:
    spec = getattr(ctx, "workflow_spec", None)
    return list(getattr(spec, "capabilities", None) or []) if spec is not None else []


async def _add_connector_to_inventory(ctx: Any, connector_id: str, info: Dict[str, Any]) -> None:
    spec = ctx.workflow_spec
    inv = spec.inventory if isinstance(spec.inventory, dict) else {}
    spec.inventory = inv
    ids = list(inv.get("connector_ids") or [])
    if connector_id in ids:
        return
    ids.append(connector_id)
    inv["connector_ids"] = ids
    tools: List[Dict[str, Any]] = []
    try:
        from app.services import connector_service

        tools = await connector_service.list_connector_tools(connector_id)
    except Exception as exc:  # noqa: BLE001
        logger.info("tool list of connector %s unavailable: %s", connector_id, exc)
    if not tools:
        logger.info("connector %s has no tool list yet; added without one", connector_id)
    names = ", ".join(t.get("name") or "" for t in tools if t.get("name")) or "(tool list unavailable)"
    line = f"- {connector_id} — {info.get('name')} (chosen by the user for {info.get('service')}): tools {names}"
    desc = inv.get("connector_descriptions") or ""
    if not desc or desc.strip() == "(none available)":
        desc = ""
    inv["connector_descriptions"] = (desc + "\n" + line).strip()


async def apply_to_workflow(ctx: Any) -> List[str]:
    """Changes the plan to the user's choices; returns one line per change."""
    if not _enabled() or getattr(ctx, "workflow_spec", None) is None:
        return []
    caps = _capabilities(ctx)
    by_id = {c.id: c for c in caps}
    changes: List[str] = []

    for connector_id, info in guidance.chosen_connectors(ctx).items():
        await _add_connector_to_inventory(ctx, connector_id, info)
        targets = info.get("used_by") or []
        for cid in targets:
            cap = by_id.get(cid)
            if cap is None or cap.kind != "activity":
                continue
            cap.kind = "connector"
            cap.connector_id = connector_id
            cap.mode_rationale = f"The user integrates {info.get('service')} through the connector '{info.get('name')}'."
            changes.append(f"{cap.name or cap.id} now uses the connector {info.get('name')}")

    for item in guidance.code_integrations(ctx):
        for cid in item.used_by or []:
            cap = by_id.get(cid)
            if cap is None or cap.kind != "connector":
                continue
            cap.kind = "activity"
            cap.connector_id = None
            cap.mode_rationale = f"The user chose code over a connector for {item.service or item.label}."
            changes.append(f"{cap.name or cap.id} is now built as code")

    steps: Dict[str, Dict[str, Any]] = dict(ctx.metadata.get(DATABASE_STEPS_KEY) or {})
    for item in guidance.databases(ctx):
        for cid in item.used_by or []:  # a database without named steps changes no step's kind
            cap = by_id.get(cid)
            if cap is None or cap.kind != "activity":
                continue
            if item.status == "database":
                steps[cid] = {"connection": item.name, "connection_id": item.connection_id, "access": item.access,
                              "tables": list(item.tables or []), "label": item.label}
                changes.append(f"{cap.name or cap.id} queries the database {item.name}")
            else:
                cap.kind = "agent"
                cap.agent_needs_tools = True
                cap.mode_rationale = (f"The database {item.name} is not connected yet, so an agent with the "
                                      f"database tools does this step.")
                changes.append(f"{cap.name or cap.id} is now an agent with the database tools for {item.name}")
    if steps:
        ctx.metadata[DATABASE_STEPS_KEY] = steps
    return changes


def _connector_ref_ids(refs: Any) -> List[str]:
    out = []
    for r in refs or []:
        cid = r if isinstance(r, str) else ((r or {}).get("connector_id") or (r or {}).get("id"))
        if cid:
            out.append(cid)
    return out


def equip_agent_spec(ctx: Any, spec: Any, cap_id: Optional[str] = None, connectors: bool = True,
                     tools: bool = True) -> List[str]:
    """Adds the chosen connectors and the database tools to an AgentSpec; returns what was added."""
    if not _enabled() or spec is None:
        return []
    added: List[str] = []
    if connectors:
        have = set(_connector_ref_ids(spec.connectors))
        for connector_id, info in guidance.chosen_connectors(ctx).items():
            used = info.get("used_by") or []
            if cap_id and used and cap_id not in used:
                continue
            if connector_id not in have:
                spec.connectors = list(spec.connectors or []) + [connector_id]
                have.add(connector_id)
                added.append(f"connector {info.get('name')}")
    if tools and guidance.databases(ctx, cap_id):
        current = list(spec.tools or [])
        for key in _db_tool_keys():
            if key not in current:
                current.append(key)
                added.append(f"tool {key}")
        spec.tools = current
    return added


def database_instructions(ctx: Any, cap_id: Optional[str] = None) -> str:
    items = guidance.databases(ctx, cap_id)
    if not items:
        return ""
    lines = ["## Databases",
             "Read the user's data with query_database and describe_database, passing the connection name. Use "
             "describe_database first when unsure of a table's columns; write only where access allows it."]
    for i in items:
        access = "read-write" if i.access == "read_write" else "read-only"
        tables = f"; tables: {', '.join(i.tables)}" if i.tables else ""
        later = "; not connected yet — report a configuration error if a query fails" if i.status == "deferred" else ""
        lines.append(f"- connection=\"{i.name}\" — {i.label or i.name} ({access}{tables}{later})")
    return "\n".join(lines)
