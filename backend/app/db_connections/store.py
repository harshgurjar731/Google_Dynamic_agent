"""CRUD for database connections.

Each connection's URL (with its password) lives only in the vault as a
``connection_string`` entry named ``<NAME>_URL``; the row holds no secret. Also renders
connections and schemas for prompts, never with a URL.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.database import SessionLocal
from app.db_connections import engines
from app.db_connections.models import DatabaseConnection

logger = logging.getLogger(__name__)

_NAME_MAX = 40


class DatabaseConnectionError(Exception):
    """A problem the person can fix (shown as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _session():
    if SessionLocal is None:
        raise DatabaseConnectionError("The platform database is not available.")
    return SessionLocal()


def normalise_name(raw: Any) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(raw or "")).strip("_").upper()
    for suffix in ("_URL", "_CONNECTION"):
        if s.endswith(suffix) and len(s) > len(suffix):
            s = s[: -len(suffix)]
    if s and s[0].isdigit():
        s = "DB_" + s
    return s[:_NAME_MAX].strip("_")


def valid_name(name: Any) -> bool:
    return isinstance(name, str) and bool(re.match(r"^[A-Z][A-Z0-9_]{0,39}$", name))


def secret_name_for(name: str) -> str:
    return f"{name}_URL"


def _loads(text: Any, default: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def to_dict(row: DatabaseConnection, with_schema: bool = False) -> Dict[str, Any]:
    spec = engines.ENGINES.get(row.engine, {})
    out = {
        "id": row.id, "name": row.name, "label": row.label or row.name, "engine": row.engine,
        "engine_label": spec.get("label", row.engine), "host": row.host or "", "port": row.port,
        "database": row.database or "", "username": row.username or "", "schema_name": row.schema_name or "",
        "ssl_mode": row.ssl_mode or "", "options": _loads(row.options, {}), "access": row.access or "read_only",
        "secret_name": row.secret_name, "allowed_tables": _loads(row.allowed_tables, []),
        "status": row.status or "untested", "last_error": row.last_error, "last_tested_at": _iso(row.last_tested_at),
        "server_version": row.server_version, "origin": row.origin or "user", "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }
    snapshot = _loads(row.schema_snapshot, {})
    out["table_count"] = len(snapshot.get("tables") or [])
    if with_schema:
        out["schema"] = snapshot
    return out


def _find(db: Any, ref: Any) -> Optional[DatabaseConnection]:
    if ref is None or ref == "":
        return None
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        row = db.get(DatabaseConnection, int(ref))
        if row is not None:
            return row
    name = normalise_name(ref)
    return db.query(DatabaseConnection).filter(DatabaseConnection.name == name).first()


def list_connections() -> List[Dict[str, Any]]:
    db = _session()
    try:
        return [to_dict(r) for r in db.query(DatabaseConnection).order_by(DatabaseConnection.name).all()]
    finally:
        db.close()


def get(ref: Any, with_schema: bool = False) -> Optional[Dict[str, Any]]:
    db = _session()
    try:
        row = _find(db, ref)
        return to_dict(row, with_schema) if row is not None else None
    finally:
        db.close()


def get_connection(ref: Any) -> Optional[Dict[str, Any]]:
    return get(ref)


def _require(ref: Any) -> Dict[str, Any]:
    found = get(ref, with_schema=True)
    if found is None:
        raise LookupError(f"There is no database connection '{ref}'.")
    return found


# --------------------------------------------------------------------------- URLs
def _url_from_form(form: Dict[str, Any]) -> str:
    if form.get("url"):
        return str(form["url"]).strip()
    engine = form.get("engine") or ""
    if engine == "sqlite":
        return engines.compose_url("sqlite", database=form.get("database") or "")
    if not form.get("host") and engine != "sqlite":
        raise DatabaseConnectionError("Enter the database host, or paste a connection URL.")
    return engines.compose_url(engine, form.get("host") or "", form.get("port"), form.get("database") or "",
                               form.get("username") or "", form.get("password") or "", form.get("ssl_mode") or "",
                               form.get("options") or None)


def url_for(ref: Any) -> str:
    """The vault entry, else ``os.environ[<NAME>_URL]`` (deployment packages)."""
    conn = get(ref)
    name = conn["name"] if conn else normalise_name(ref)
    secret = (conn or {}).get("secret_name") or secret_name_for(name)
    try:
        from app.vault import store as vault_store

        res = vault_store.resolve([secret], consumer=f"database:{name}", actor="runtime")
        if res.values.get(secret):
            return res.values[secret]
    except Exception as exc:  # noqa: BLE001
        logger.debug("vault lookup for %s failed: %s", secret, exc)
    value = os.environ.get(secret)
    if value:
        return value
    raise LookupError(f"The URL of database connection '{name}' is not in the vault ({secret}).")


# --------------------------------------------------------------------------- tests
def test_form(form: Dict[str, Any]) -> Dict[str, Any]:
    url = _url_from_form(form)
    if not form.get("password") and form.get("name") and not form.get("url"):
        existing = get(form["name"])
        if existing:
            try:
                parts = engines.parse_url(url_for(existing["name"]))
                url = _url_from_form({**form, "password": parts.get("password") or ""})
            except LookupError:
                pass
    return engines.test(url)


def _apply_test(db: Any, row: DatabaseConnection, result: Dict[str, Any], url: Optional[str]) -> None:
    row.last_tested_at = _now()
    if result.get("ok"):
        row.status = "ok"
        row.last_error = None
        row.server_version = result.get("server_version")
        if url:
            try:
                row.schema_snapshot = json.dumps(engines.introspect(url, row.schema_name or None))
            except Exception as exc:  # noqa: BLE001
                logger.info("schema snapshot of %s failed: %s", row.name, exc)
    else:
        row.status = "error"
        row.last_error = result.get("error")


def test_saved(ref: Any) -> Dict[str, Any]:
    db = _session()
    try:
        row = _find(db, ref)
        if row is None:
            raise LookupError(f"There is no database connection '{ref}'.")
        try:
            url = url_for(row.name)
        except LookupError as exc:
            result = {"ok": False, "error": str(exc)}
            url = None
        else:
            result = engines.test(url)
        _apply_test(db, row, result, url)
        db.commit()
        return {**result, "connection": to_dict(row)}
    finally:
        db.close()


# --------------------------------------------------------------------------- writes
def _vault_enabled() -> bool:
    from app.config import settings

    return bool(getattr(settings, "VAULT_ENABLED", True))


def create(form: Dict[str, Any]) -> Dict[str, Any]:
    from app.vault import store as vault_store

    if not _vault_enabled():
        raise DatabaseConnectionError("Database connections need the vault (VAULT_ENABLED), which keeps their "
                                      "passwords.")
    name = normalise_name(form.get("name") or form.get("label") or form.get("database"))
    if not valid_name(name):
        raise DatabaseConnectionError("Give the connection a name of letters, digits and underscores.")
    url = _url_from_form(form)
    parts = engines.parse_url(url)
    result = engines.test(url)
    if not result.get("ok") and not form.get("save_untested"):
        raise DatabaseConnectionError(f"Could not connect: {result.get('error')}")
    db = _session()
    try:
        if db.query(DatabaseConnection).filter(DatabaseConnection.name == name).first() is not None:
            raise DatabaseConnectionError(f"A database connection named {name} already exists.")
    finally:
        db.close()
    secret = secret_name_for(name)
    existing = vault_store.get_secret(secret)
    if existing:
        vault_store.set_value(secret, url)
        created_secret = False
    else:
        vault_store.create_secret(secret, url, kind="connection_string", label=form.get("label") or name,
                                  service="database", description=f"Connection URL of database {name}",
                                  origin="settings", origin_ref=name)
        created_secret = True
    db = _session()
    try:
        row = DatabaseConnection(
            name=name, label=form.get("label") or name, engine=parts["engine"], host=parts.get("host") or "",
            port=parts.get("port"), database=parts.get("database") or "", username=parts.get("username") or "",
            schema_name=form.get("schema_name") or "", ssl_mode=parts.get("ssl_mode") or "",
            options=json.dumps(parts.get("options") or {}), access=form.get("access") or "read_only",
            secret_name=secret, allowed_tables=json.dumps(list(form.get("allowed_tables") or [])),
            status="untested", origin=form.get("origin") or "user")
        _apply_test(db, row, result, url if result.get("ok") else None)
        db.add(row)
        db.commit()
        db.refresh(row)
        return to_dict(row, with_schema=True)
    except Exception:
        db.rollback()
        if created_secret:
            try:
                vault_store.delete_secret(secret)
            except Exception:  # noqa: BLE001
                pass
        raise
    finally:
        db.close()


_DETAIL_FIELDS = ("engine", "host", "port", "database", "username", "password", "ssl_mode", "options", "url")


def update(ref: Any, changes: Dict[str, Any]) -> Dict[str, Any]:
    from app.vault import store as vault_store

    db = _session()
    try:
        row = _find(db, ref)
        if row is None:
            raise LookupError(f"There is no database connection '{ref}'.")
        for key in ("label", "access", "schema_name"):
            if changes.get(key) is not None:
                setattr(row, key, changes[key])
        if changes.get("allowed_tables") is not None:
            row.allowed_tables = json.dumps(list(changes["allowed_tables"] or []))
        url = None
        if any(changes.get(k) not in (None, "") for k in _DETAIL_FIELDS):
            if changes.get("url"):
                url = str(changes["url"]).strip()
            else:
                try:
                    current = engines.parse_url(url_for(row.name))
                except LookupError:
                    current = {}
                form = {"engine": changes.get("engine") or row.engine, "host": changes.get("host", row.host),
                        "port": changes.get("port", row.port), "database": changes.get("database", row.database),
                        "username": changes.get("username", row.username),
                        "password": changes.get("password") or current.get("password") or "",
                        "ssl_mode": changes.get("ssl_mode", row.ssl_mode),
                        "options": changes.get("options") or _loads(row.options, {})}
                url = _url_from_form(form)
            parts = engines.parse_url(url)
            row.engine, row.host, row.port = parts["engine"], parts.get("host") or "", parts.get("port")
            row.database, row.username = parts.get("database") or "", parts.get("username") or ""
            row.ssl_mode, row.options = parts.get("ssl_mode") or "", json.dumps(parts.get("options") or {})
            secret = row.secret_name or secret_name_for(row.name)
            if vault_store.get_secret(secret):
                vault_store.set_value(secret, url)
            else:
                vault_store.create_secret(secret, url, kind="connection_string", label=row.label or row.name,
                                          service="database", origin="settings", origin_ref=row.name)
            row.secret_name = secret
        else:
            try:
                url = url_for(row.name)
            except LookupError:
                url = None
        result = engines.test(url) if url else {"ok": False, "error": "No connection URL is stored."}
        _apply_test(db, row, result, url)
        db.commit()
        db.refresh(row)
        return to_dict(row, with_schema=True)
    finally:
        db.close()


def delete(ref: Any, keep_secret: bool = False) -> bool:
    from app.vault import store as vault_store

    db = _session()
    try:
        row = _find(db, ref)
        if row is None:
            return False
        secret = row.secret_name
        db.delete(row)
        db.commit()
    finally:
        db.close()
    if secret and not keep_secret:
        try:
            vault_store.delete_secret(secret)
        except Exception as exc:  # noqa: BLE001
            logger.info("vault entry %s not deleted: %s", secret, exc)
    return True


# --------------------------------------------------------------------------- prompts
def catalogue() -> List[Dict[str, Any]]:
    out = []
    for c in list_connections():
        full = get(c["name"], with_schema=True) or c
        tables = [t["name"] for t in (full.get("schema") or {}).get("tables") or []]
        allowed = c.get("allowed_tables") or []
        if allowed:
            tables = [t for t in tables if t in allowed]
        out.append({"name": c["name"], "label": c["label"], "engine": c["engine"], "database": c["database"],
                    "access": c["access"], "status": c["status"], "tables": tables[:60]})
    return out


def schema_text(ref: Any, tables: Optional[List[str]] = None) -> str:
    conn = _require(ref)
    allowed = set(conn.get("allowed_tables") or [])
    wanted = set(tables or [])
    lines = []
    for t in (conn.get("schema") or {}).get("tables") or []:
        if allowed and t["name"] not in allowed:
            continue
        if wanted and t["name"] not in wanted:
            continue
        cols = ", ".join(f"{c['name']} {c['type']}" + (" PK" if c["name"] in (t.get("primary_key") or []) else "")
                         for c in t.get("columns") or [])
        lines.append(f"{t['name']}({cols})")
    return "\n".join(lines) or "(no tables known — test the connection to read its schema)"


def describe(ref: Any) -> str:
    conn = _require(ref)
    return (f"{conn['name']}: {conn['engine_label']} database '{conn['database']}' ({conn['access'].replace('_', '-')})"
            f"\n{schema_text(ref)}")
