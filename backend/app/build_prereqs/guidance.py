"""Tells later decisions and code specifications what was settled with the user.

``block`` is a prompt section for design decisions; ``code_guidance`` gives lines for
``CodeNeed.guidance`` naming the exact vault secrets code must read. Both are empty when
nothing was settled, so prompts are unchanged when a build needs nothing.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.build_prereqs.models import METADATA_KEY, PrereqItem

_HEADER = "## Build prerequisites (settled with the user before building — follow them)"


def items(ctx: Any) -> List[PrereqItem]:
    record = (getattr(ctx, "metadata", None) or {}).get(METADATA_KEY) or {}
    out = []
    for raw in record.get("items") or []:
        if isinstance(raw, PrereqItem):
            out.append(raw)
        elif isinstance(raw, dict):
            out.append(PrereqItem.from_dict(raw))
    return out


def _applies(item: PrereqItem, capability_id: Optional[str]) -> bool:
    return not capability_id or not item.used_by or capability_id in item.used_by


def _service(item: PrereqItem) -> str:
    return item.service or item.label or item.key


def _integration_line(item: PrereqItem, for_code: bool) -> str:
    svc = _service(item)
    ops = "; ".join(item.operations or [])
    if item.status == "connector":
        name = item.connector_name or item.connector_id
        if for_code:
            return (f"Do NOT call {svc}'s API from this code: the user integrates {svc} through the connector "
                    f"'{name}', which other steps use.")
        return (f"{svc} is integrated through the connector '{name}' (id {item.connector_id}), chosen by the user"
                f"{' — for: ' + ops if ops else ''}. Use that connector for {svc}; do not build code that calls "
                f"its API.")
    if item.status == "code":
        if for_code:
            return (f"{svc} is integrated by this code calling {svc}'s API directly — the user chose code over a "
                    f"connector; use the credentials listed here.")
        return (f"{svc} is integrated by code (an activity or a tool calling its API), not a connector — the user "
                f"chose this{'; it must: ' + ops if ops else ''}.")
    if item.status == "skipped":
        line = f"Do NOT use {svc}: the user chose to proceed without it."
        instead = item.instruction or item.alternative
        return f"{line} Instead: {instead}" if instead else \
            f"{line} Do that part another way, or say plainly that it cannot be done."
    return ""


def _database_line(item: PrereqItem, for_code: bool) -> str:
    label = item.label or item.name
    if item.status in ("database", "deferred"):
        if for_code:
            return (f"Never open a database connection in this code: the {label} is the database connection "
                    f"{item.name}, read by a database query step or by the query_database tool. Take its data as "
                    f"this code's input.")
        tables = f" (tables: {', '.join(item.tables)})" if item.tables else ""
        access = "read-write" if item.access == "read_write" else "read-only"
        line = (f"The {label}{tables} is the user's database connection {item.name} ({access}). Agents read it "
                f"with the tools query_database and describe_database, passing connection=\"{item.name}\"; a "
                f"deterministic step that only reads or writes it is a database query activity.")
        if item.status == "deferred":
            line += " It is not connected yet; until it is, queries report a configuration error."
        return line
    if item.status == "skipped":
        line = f"Do NOT use the {label}: the user chose to proceed without it."
        instead = item.instruction or item.alternative
        return f"{line} Instead: {instead}" if instead else \
            f"{line} Use what the run input provides, or say plainly what cannot be done."
    return ""


def _line(item: PrereqItem, for_code: bool) -> str:
    if item.status == "not_needed":
        return ""
    if item.category == "integration":
        return _integration_line(item, for_code)
    if item.category == "database":
        return _database_line(item, for_code)
    label = item.label or item.name or item.key
    if item.status in ("vault", "environment", "deferred"):
        if for_code:
            return (f"{label} is stored in the platform vault as `{item.name}`. List \"{item.name}\" in \"secrets\" "
                    f"and read the credential from kwargs['_secrets']['{item.name}']; never hard-code or invent it, "
                    f"and return a configuration_error envelope when it is absent.")
        later = " (to be added before the first run)" if item.status == "deferred" else ""
        return (f"{label} is provided to the receiving code as the secret `{item.name}`{later}; design for it, "
                f"never ask for or embed its value.")
    if item.status == "answered":
        return f"The user stated — {label}: {item.value}"
    if item.status == "skipped":
        svc = item.service or label
        instead = item.instruction or item.alternative
        if instead:
            return f"Do NOT use {svc}: {label} was not provided. Instead: {instead}"
        return f"{label} was not provided; do without it and say plainly what that limits."
    return ""


def _lines(ctx: Any, capability_id: Optional[str], for_code: bool) -> List[str]:
    out = []
    for item in items(ctx):
        if not _applies(item, capability_id):
            continue
        line = _line(item, for_code)
        if line and line not in out:
            out.append(line)
    return out


def block(ctx: Any, capability_id: Optional[str] = None) -> str:
    lines = _lines(ctx, capability_id, for_code=False)
    return f"{_HEADER}\n" + "\n".join(f"- {line}" for line in lines) if lines else ""


def code_guidance(ctx: Any, capability_id: Optional[str] = None) -> List[str]:
    return _lines(ctx, capability_id, for_code=True)


def settled_names(ctx: Any) -> Dict[str, str]:
    return {i.name: i.status for i in items(ctx) if i.name and i.settled}


# --------------------------------------------------------------------------- what the pipelines apply
def chosen_connectors(ctx: Any) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for i in items(ctx):
        if i.category != "integration" or i.status != "connector" or not i.connector_id:
            continue
        entry = out.setdefault(i.connector_id, {"name": i.connector_name or i.connector_id,
                                                "service": _service(i), "used_by": []})
        entry["used_by"] = list(dict.fromkeys(entry["used_by"] + list(i.used_by or [])))
    return out


def code_integrations(ctx: Any) -> List[PrereqItem]:
    return [i for i in items(ctx) if i.category == "integration" and i.status == "code"]


def databases(ctx: Any, capability_id: Optional[str] = None) -> List[PrereqItem]:
    return [i for i in items(ctx) if i.category == "database" and i.status in ("database", "deferred")
            and _applies(i, capability_id)]
