"""Native agent tools ``query_database`` and ``describe_database``.

Registered into ``tool_registry.FUNCTION_TOOLS`` / ``NATIVE_EXECUTORS``. The
allowed-tables check is a regex over FROM/JOIN/INTO/UPDATE: best effort, not a parser.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from app.db_connections import engines

TOOL_KEYS = ("query_database", "describe_database")

TOOL_SPECS: Dict[str, Dict[str, Any]] = {
    "query_database": {
        "type": "function",
        "function": {
            "name": "query_database",
            "description": "Run one SQL statement on a connected database and return the rows. Use describe_database "
                           "first to see the tables. Writes are allowed only on read-write connections.",
            "parameters": {
                "type": "object",
                "properties": {
                    "connection": {"type": "string", "description": "The connection name, e.g. CLAIMS_DB."},
                    "sql": {"type": "string", "description": "One SQL statement. Use :name for parameters."},
                    "params": {"type": "object", "description": "Values for the :name parameters."},
                    "max_rows": {"type": "integer", "description": "At most this many rows (default 100)."},
                },
                "required": ["connection", "sql"],
            },
        },
    },
    "describe_database": {
        "type": "function",
        "function": {
            "name": "describe_database",
            "description": "Describe a connected database: its engine, whether it is read-only, and its tables "
                           "with their columns.",
            "parameters": {
                "type": "object",
                "properties": {
                    "connection": {"type": "string", "description": "The connection name, e.g. CLAIMS_DB."},
                    "tables": {"type": "array", "items": {"type": "string"},
                               "description": "Only these tables (optional)."},
                },
                "required": ["connection"],
            },
        },
    },
}

_TABLE_RE = re.compile(r"\b(?:from|join|into|update)\s+([A-Za-z_][\w.\"`\[\]]*)", re.I)


def _envelope_error(kind: str, message: str) -> str:
    return json.dumps({"status": "error", "error_type": kind, "message": message})


def _connection(name: str) -> Optional[Dict[str, Any]]:
    from app.db_connections import store as db_store

    return db_store.get(name)


def _unknown(name: str) -> str:
    from app.db_connections import store as db_store

    known = [c["name"] for c in db_store.list_connections()]
    return _envelope_error("not_found", f"There is no database connection '{name}'. Known connections: "
                                        f"{', '.join(known) or 'none'}.")


def _tables_in(sql: str) -> List[str]:
    out = []
    for raw in _TABLE_RE.findall(sql or ""):
        name = raw.strip('"`[]').split(".")[-1].strip('"`[]')
        if name and name not in out:
            out.append(name)
    return out


def query_database(connection: str = "", sql: str = "", params: Optional[Dict[str, Any]] = None,
                   max_rows: int = 100, **_: Any) -> str:
    from app.db_connections import store as db_store

    conn = _connection(connection)
    if conn is None:
        return _unknown(connection)
    allowed = set(conn.get("allowed_tables") or [])
    if allowed:
        outside = [t for t in _tables_in(sql) if t not in allowed]
        if outside:
            return _envelope_error("refused", f"{conn['name']} only allows the tables {', '.join(sorted(allowed))}; "
                                              f"the statement uses {', '.join(outside)}.")
    try:
        url = db_store.url_for(conn["name"])
    except LookupError as exc:
        return _envelope_error("configuration_error", str(exc))
    try:
        from app.services.workflow_engine import dry_run

        dry = dry_run.active()
    except Exception:  # noqa: BLE001
        dry = False
    try:
        result = engines.run(url, sql, params or {}, allow_write=conn.get("access") == "read_write",
                             max_rows=max_rows or 100, dry_run=dry)
    except engines.EngineError as exc:
        return _envelope_error("database_error", str(exc))
    return json.dumps({"status": "success", "data": result, "source": {"connection": conn["name"]}}, default=str)


def describe_database(connection: str = "", tables: Optional[List[str]] = None, **_: Any) -> str:
    from app.db_connections import store as db_store

    conn = _connection(connection)
    if conn is None:
        return _unknown(connection)
    return json.dumps({"status": "success", "data": {
        "connection": conn["name"], "engine": conn["engine_label"], "access": conn["access"],
        "schema": db_store.schema_text(conn["name"], tables)}})


EXECUTORS = {"query_database": query_database, "describe_database": describe_database}
