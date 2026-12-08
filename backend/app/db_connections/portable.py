"""Move database connections and query activities into a deployment package and back.

URLs never travel: the package's ``.env`` supplies ``<NAME>_URL``.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Iterable, List

logger = logging.getLogger(__name__)

_CONN_FIELDS = ("name", "label", "engine", "host", "port", "database", "username", "schema_name", "ssl_mode",
                "options", "access", "secret_name", "allowed_tables")
_QUERY_FIELDS = ("name", "description", "connection_name", "sql", "mode", "input_schema", "output_schema", "returns",
                 "param_map", "output_path", "max_rows", "workflow_name", "capability_id", "version")


def export(connection_names: Iterable[str], query_names: Iterable[str] = ()) -> Dict[str, Any]:
    from app.db_connections import queries, store

    conns = []
    for name in sorted(set(connection_names or [])):
        c = store.get(name, with_schema=True)
        if c is None:
            raise LookupError(f"The database connection '{name}' no longer exists.")
        entry = {k: c.get(k) for k in _CONN_FIELDS}
        entry["schema_snapshot"] = c.get("schema") or {}
        conns.append(entry)
    qs = []
    for name in sorted(set(query_names or [])):
        q = queries.get(name)
        if q is None:
            raise LookupError(f"The query activity '{name}' no longer exists.")
        qs.append({k: q.get(k) for k in _QUERY_FIELDS})
    return {"connections": conns, "queries": qs}


def import_seed(data: Dict[str, Any]) -> List[str]:
    from app.database import SessionLocal
    from app.db_connections import engines, store
    from app.db_connections.models import DatabaseConnection, DatabaseQuery
    from app.db_setup import prepare_database

    prepare_database(seed_rules=False)
    db = SessionLocal()
    try:
        for c in data.get("connections") or []:
            row = db.query(DatabaseConnection).filter(DatabaseConnection.name == c["name"]).first()
            if row is None:
                row = DatabaseConnection(name=c["name"], engine=c.get("engine") or "sqlite")
                db.add(row)
            for key in _CONN_FIELDS:
                if key == "name" or key not in c:
                    continue
                value = c[key]
                if key in ("options", "allowed_tables"):
                    value = json.dumps(value if value is not None else ({} if key == "options" else []))
                setattr(row, key, value)
            row.schema_snapshot = json.dumps(c.get("schema_snapshot") or {})
            row.origin = "package"
        for q in data.get("queries") or []:
            row = db.query(DatabaseQuery).filter(DatabaseQuery.name == q["name"]).first()
            if row is None:
                row = DatabaseQuery(name=q["name"], connection_name=q["connection_name"], sql=q["sql"])
                db.add(row)
            for key in _QUERY_FIELDS:
                if key == "name" or key not in q:
                    continue
                value = q[key]
                if key in ("input_schema", "output_schema", "param_map"):
                    value = json.dumps(value or {})
                setattr(row, key, value)
        db.commit()
    finally:
        db.close()
    lines = []
    for c in data.get("connections") or []:
        try:
            url = store.url_for(c["name"])
        except LookupError:
            lines.append(f"{c['name']}: no URL — set {c.get('secret_name') or c['name'] + '_URL'} in .env")
            continue
        result = engines.test(url)
        lines.append(f"{c['name']}: " + ("connected" if result.get("ok") else f"unreachable ({result.get('error')})"))
    return lines


def connections_in_text(text: str, known: Iterable[str]) -> List[str]:
    """Connection names an agent's instructions mention (the build writes them there)."""
    found = []
    for name in known or []:
        if name and re.search(rf"\b{re.escape(name)}\b", text or ""):
            found.append(name)
    return found
