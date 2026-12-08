"""Database query activities: saved parameterised statements a workflow step runs.

A query activity has the tool name ``dbq_<snake>`` and is shaped to the workflow's data
contract: each ``:param`` is resolved by a dot path into the step's arguments
(``param_map``) and the rows are placed at ``output_path`` in the result. Errors are
``{status: "error", ...}`` envelopes so the step fails visibly.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.database import SessionLocal
from app.db_connections import engines
from app.db_connections.models import DatabaseQuery

logger = logging.getLogger(__name__)

PREFIX = "dbq_"


class QueryError(Exception):
    """A query activity cannot be saved as given."""


def _session():
    if SessionLocal is None:
        raise QueryError("The platform database is not available.")
    return SessionLocal()


def _loads(text: Any, default: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


def is_query_tool(name: Any) -> bool:
    return isinstance(name, str) and name.startswith(PREFIX)


def _snake(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return (s or "query")[:48]


def to_dict(row: DatabaseQuery) -> Dict[str, Any]:
    return {"id": row.id, "name": row.name, "description": row.description or "",
            "connection_name": row.connection_name, "sql": row.sql, "mode": row.mode or "read",
            "input_schema": _loads(row.input_schema, {}), "output_schema": _loads(row.output_schema, {}),
            "returns": row.returns or "many", "param_map": _loads(row.param_map, {}),
            "output_path": row.output_path or "", "max_rows": row.max_rows or engines.DEFAULT_MAX_ROWS,
            "workflow_name": row.workflow_name, "capability_id": row.capability_id, "version": row.version or 1}


def get(ref: Any) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = None
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            row = db.get(DatabaseQuery, int(ref))
        if row is None:
            row = db.query(DatabaseQuery).filter(DatabaseQuery.name == ref).first()
        return to_dict(row) if row is not None else None
    finally:
        db.close()


def get_by_tool_name(name: str) -> Optional[Dict[str, Any]]:
    return get(name)


def list_queries(connection_name: Optional[str] = None) -> List[Dict[str, Any]]:
    db = _session()
    try:
        q = db.query(DatabaseQuery)
        if connection_name:
            q = q.filter(DatabaseQuery.connection_name == connection_name)
        return [to_dict(r) for r in q.order_by(DatabaseQuery.name).all()]
    finally:
        db.close()


# --------------------------------------------------------------------------- contract
def _schema_at(schema: Any, path: List[str]) -> Any:
    cur = schema
    for part in path:
        if not isinstance(cur, dict):
            return None
        t = cur.get("type")
        if t == "array" or (isinstance(t, list) and "array" in t):
            cur = cur.get("items")
            if part.isdigit() or part == "*":
                continue
        props = (cur or {}).get("properties") if isinstance(cur, dict) else None
        if not isinstance(props, dict) or part not in props:
            return None
        cur = props[part]
    return cur


def check_param_map(sql: str, param_map: Dict[str, str], input_schema: Optional[Dict[str, Any]]) -> List[str]:
    problems: List[str] = []
    params = engines.bound_parameters(sql)
    for p in params:
        path = (param_map or {}).get(p)
        if not path:
            problems.append(f"Statement parameter :{p} is not mapped to an input.")
            continue
        if input_schema and input_schema.get("properties") and _schema_at(input_schema, path.split(".")) is None:
            problems.append(f"Parameter :{p} reads '{path}', which the step's input contract does not have.")
    for p in (param_map or {}):
        if p not in params:
            problems.append(f"param_map names :{p}, which the statement does not use.")
    return problems


def save(connection_name: str, sql: str, description: str = "", input_schema: Optional[Dict[str, Any]] = None,
         output_schema: Optional[Dict[str, Any]] = None, returns: str = "many",
         param_map: Optional[Dict[str, str]] = None, output_path: str = "", max_rows: int = engines.DEFAULT_MAX_ROWS,
         workflow_name: Optional[str] = None, capability_id: Optional[str] = None,
         name_hint: Optional[str] = None) -> Dict[str, Any]:
    from app.db_connections import store as db_store

    conn = db_store.get(connection_name)
    if conn is None:
        raise QueryError(f"There is no database connection '{connection_name}'.")
    kind = engines.classify(sql)
    if kind in ("multiple", "destructive"):
        raise QueryError("A query activity is one statement that reads or changes rows (no schema changes).")
    if kind == "write" and conn["access"] != "read_write":
        raise QueryError(f"The statement changes data, but {conn['name']} is read-only.")
    problems = check_param_map(sql, param_map or {}, input_schema)
    if problems:
        raise QueryError("; ".join(problems))
    db = _session()
    try:
        same = (db.query(DatabaseQuery).filter(DatabaseQuery.connection_name == conn["name"],
                                               DatabaseQuery.sql == sql.strip()).first())
        if same is not None and _loads(same.param_map, {}) == (param_map or {}) \
                and (same.output_path or "") == (output_path or ""):
            return to_dict(same)
        base = PREFIX + _snake(name_hint or description or f"{conn['name']}_query")
        name = base
        n = 2
        while db.query(DatabaseQuery).filter(DatabaseQuery.name == name).first() is not None:
            name = f"{base}_{n}"
            n += 1
        row = DatabaseQuery(name=name, description=description or "", connection_name=conn["name"], sql=sql.strip(),
                            mode="write" if kind == "write" else "read",
                            input_schema=json.dumps(input_schema or {}), output_schema=json.dumps(output_schema or {}),
                            returns=returns if returns in ("one", "many") else "many",
                            param_map=json.dumps(param_map or {}), output_path=output_path or "",
                            max_rows=max(1, min(int(max_rows or engines.DEFAULT_MAX_ROWS), engines.HARD_MAX_ROWS)),
                            workflow_name=workflow_name, capability_id=capability_id)
        db.add(row)
        db.commit()
        db.refresh(row)
        return to_dict(row)
    finally:
        db.close()


def update(ref: Any, changes: Dict[str, Any]) -> Dict[str, Any]:
    current = get(ref)
    if current is None:
        raise LookupError(f"There is no query activity '{ref}'.")
    sql = (changes.get("sql") or current["sql"]).strip()
    kind = engines.classify(sql)
    if kind in ("multiple", "destructive"):
        raise QueryError("A query activity is one statement that reads or changes rows (no schema changes).")
    if ("write" if kind == "write" else "read") != current["mode"]:
        raise QueryError(f"The statement must keep this activity's mode ({current['mode']}).")
    param_map = changes.get("param_map") if changes.get("param_map") is not None else current["param_map"]
    problems = check_param_map(sql, param_map, current["input_schema"])
    if problems:
        raise QueryError("; ".join(problems))
    db = _session()
    try:
        row = db.query(DatabaseQuery).filter(DatabaseQuery.name == current["name"]).first()
        row.sql = sql
        row.param_map = json.dumps(param_map or {})
        if changes.get("description") is not None:
            row.description = changes["description"]
        if changes.get("output_path") is not None:
            row.output_path = changes["output_path"]
        if changes.get("max_rows") is not None:
            row.max_rows = max(1, min(int(changes["max_rows"]), engines.HARD_MAX_ROWS))
        row.version = (row.version or 1) + 1
        db.commit()
        db.refresh(row)
        return to_dict(row)
    finally:
        db.close()


def delete(ref: Any) -> bool:
    db = _session()
    try:
        row = db.query(DatabaseQuery).filter(DatabaseQuery.name == ref).first()
        if row is None:
            return False
        db.delete(row)
        db.commit()
        return True
    finally:
        db.close()


# --------------------------------------------------------------------------- run
def _dig(value: Any, path: str) -> Any:
    cur = value
    for part in [p for p in (path or "").split(".") if p]:
        if isinstance(cur, list):
            if part.isdigit() and int(part) < len(cur):
                cur = cur[int(part)]
            elif cur:
                cur = cur[0].get(part) if isinstance(cur[0], dict) else None
            else:
                return None
        elif isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        else:
            return None
    return cur


def _place(path: str, value: Any) -> Any:
    out: Any = value
    for part in reversed([p for p in (path or "").split(".") if p]):
        out = {part: out}
    return out


def _err(kind: str, message: str) -> Dict[str, Any]:
    return {"status": "error", "error_type": kind, "message": message}


def execute(name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from app.db_connections import store as db_store

    q = get(name)
    if q is None:
        return _err("not_found", f"There is no query activity '{name}'.")
    args = dict(arguments or {})
    params: Dict[str, Any] = {}
    missing = []
    for p in engines.bound_parameters(q["sql"]):
        path = q["param_map"].get(p) or p
        value = _dig(args, path)
        if value is None and path not in args:
            missing.append(p)
        params[p] = value
    if missing:
        return _err("validation_error", f"Missing value(s) for :{', :'.join(missing)}.")
    conn = db_store.get(q["connection_name"])
    try:
        url = db_store.url_for(q["connection_name"])
    except LookupError as exc:
        return _err("configuration_error", str(exc))
    allow_write = q["mode"] == "write" and (conn is None or conn.get("access") == "read_write")
    try:
        from app.services.workflow_engine import dry_run

        dry = dry_run.active()
    except Exception:  # noqa: BLE001
        dry = False
    try:
        result = engines.run(url, q["sql"], params, allow_write=allow_write, max_rows=q["max_rows"], dry_run=dry)
    except engines.EngineError as exc:
        return _err("database_error", str(exc))
    source = {"connection": q["connection_name"], "query": q["name"]}
    rows = result.get("rows") or []
    if result.get("dry_run"):
        return {"status": "success", "data": {"dry_run": True, "note": result.get("note")}, "source": source}
    if q["mode"] == "write":
        data: Any = {"affected_rows": result.get("affected_rows", 0)}
        return {"status": "success", "data": _place(q["output_path"], data) if q["output_path"] else data,
                "source": source}
    if q["returns"] == "one":
        if not rows:
            return _err("not_found", "No row matched.")
        payload: Any = rows[0]
        if not q["output_path"]:
            payload = {"found": True, **rows[0]}
    else:
        payload = rows
        if not q["output_path"]:
            payload = {"rows": rows, "row_count": len(rows), "truncated": result.get("truncated", False)}
    data = _place(q["output_path"], payload) if q["output_path"] else payload
    return {"status": "success", "data": data, "source": source}


def tool_spec(name: str) -> Optional[Dict[str, Any]]:
    q = get(name)
    if q is None:
        return None
    params = q["input_schema"] or {"type": "object", "properties": {}}
    return {"type": "function", "function": {"name": q["name"], "description": q["description"] or q["name"],
                                             "parameters": params}}


def catalogue_entry(q: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": q["name"], "description": q["description"], "purpose": "activity", "kind": "database",
            "connection": q["connection_name"], "mode": q["mode"], "input_schema": q["input_schema"],
            "output_schema": q["output_schema"], "status": "approved", "version": q["version"]}
