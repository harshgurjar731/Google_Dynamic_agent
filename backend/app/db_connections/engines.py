"""Engine-level operations on a user's database.

Composing and parsing connection URLs, and connecting to test, introspect, and run one
guarded statement. Every operation opens a NullPool engine and disposes it, so no
connection to a user database outlives the call.
"""
from __future__ import annotations

import datetime as _dt
import decimal
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

ENGINES: Dict[str, Dict[str, Any]] = {
    "postgresql": {"label": "PostgreSQL", "driver": "postgresql+psycopg2", "port": 5432, "pip": "psycopg2-binary"},
    "mysql": {"label": "MySQL", "driver": "mysql+pymysql", "port": 3306, "pip": "pymysql"},
    "mariadb": {"label": "MariaDB", "driver": "mysql+pymysql", "port": 3306, "pip": "pymysql"},
    "mssql": {"label": "SQL Server", "driver": "mssql+pymssql", "port": 1433, "pip": "pymssql"},
    "sqlite": {"label": "SQLite", "driver": "sqlite", "port": None, "pip": ""},
}
DEFAULT_MAX_ROWS = 500
HARD_MAX_ROWS = 5000
CONNECT_TIMEOUT_SECONDS = 10
STATEMENT_TIMEOUT_SECONDS = 30

_READ_START = ("select", "with", "show", "describe", "desc", "explain", "pragma", "values", "table")
_DDL_START = ("create", "drop", "alter", "truncate", "grant", "revoke", "comment", "rename", "attach", "detach",
              "vacuum", "reindex", "analyze", "cluster", "lock")
_WRITE_WORDS = re.compile(r"\b(insert|update|delete|merge|upsert|drop|alter|create|truncate|grant|revoke|into|"
                          r"attach|detach|vacuum|lock)\b", re.I)
_DESTRUCTIVE_WORDS = re.compile(r"\b(drop|truncate|alter|grant|revoke)\b", re.I)


class EngineError(Exception):
    """A user-facing database error (redacted, first line only)."""


# --------------------------------------------------------------------------- URLs
def compose_url(engine: str, host: str = "", port: Any = None, database: str = "", username: str = "",
                password: str = "", ssl_mode: str = "", options: Optional[Dict[str, Any]] = None) -> str:
    spec = ENGINES.get(engine)
    if spec is None:
        raise EngineError(f"Unknown database engine '{engine}'. Use one of: {', '.join(ENGINES)}.")
    if engine == "sqlite":
        return f"sqlite:///{database}"
    auth = ""
    if username:
        auth = quote(username, safe="")
        if password:
            auth += ":" + quote(password, safe="")
        auth += "@"
    port = port or spec["port"]
    url = f"{spec['driver']}://{auth}{host}{':' + str(port) if port else ''}/{quote(database or '', safe='')}"
    params = dict(options or {})
    if ssl_mode:
        if engine == "postgresql":
            params["sslmode"] = ssl_mode
        elif engine in ("mysql", "mariadb"):
            params["ssl"] = "true"
    if params:
        url += "?" + urlencode(params)
    return url


def parse_url(url: str) -> Dict[str, Any]:
    if not url:
        raise EngineError("Enter a connection URL.")
    if url.startswith("sqlite"):
        return {"engine": "sqlite", "host": "", "port": None, "database": url.split(":///", 1)[-1], "username": "",
                "password": "", "ssl_mode": "", "options": {}}
    parts = urlsplit(url)
    scheme = parts.scheme.split("+", 1)[0]
    engine = {"postgres": "postgresql", "postgresql": "postgresql", "mysql": "mysql", "mariadb": "mariadb",
              "mssql": "mssql", "sqlserver": "mssql"}.get(scheme)
    if engine is None:
        raise EngineError(f"Unsupported database URL scheme '{parts.scheme}'.")
    options = dict(parse_qsl(parts.query))
    ssl_mode = options.pop("sslmode", "") or ("require" if options.pop("ssl", "") in ("true", "1") else "")
    return {"engine": engine, "host": parts.hostname or "", "port": parts.port,
            "database": unquote(parts.path.lstrip("/")), "username": unquote(parts.username or ""),
            "password": unquote(parts.password or ""), "ssl_mode": ssl_mode, "options": options}


def redact(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"(://[^:/@\s]+:)[^@\s]+@", r"\1***@", s)
    s = re.sub(r"(password|pwd)=([^&\s;]+)", r"\1=***", s, flags=re.I)
    return s


def _strip_flags(url: str) -> Tuple[str, bool]:
    """Remove the ``ssl=true`` flag (MySQL) before SQLAlchemy sees it."""
    if "?" not in url:
        return url, False
    base, query = url.split("?", 1)
    params = parse_qsl(query)
    ssl = any(k == "ssl" and v.lower() in ("true", "1") for k, v in params)
    kept = [(k, v) for k, v in params if k != "ssl"]
    return (base + ("?" + urlencode(kept) if kept else "")), ssl


def _engine_name(url: str) -> str:
    scheme = url.split(":", 1)[0].split("+", 1)[0]
    return {"postgres": "postgresql"}.get(scheme, scheme)


def _connect_args(url: str, ssl: bool) -> Dict[str, Any]:
    name = _engine_name(url)
    if name == "postgresql":
        return {"connect_timeout": CONNECT_TIMEOUT_SECONDS,
                "options": f"-c statement_timeout={STATEMENT_TIMEOUT_SECONDS * 1000}"}
    if name in ("mysql", "mariadb"):
        args: Dict[str, Any] = {"connect_timeout": CONNECT_TIMEOUT_SECONDS, "read_timeout": STATEMENT_TIMEOUT_SECONDS,
                                "write_timeout": STATEMENT_TIMEOUT_SECONDS}
        if ssl:
            args["ssl"] = {"ssl": True}
        return args
    if name == "mssql":
        return {"login_timeout": CONNECT_TIMEOUT_SECONDS, "timeout": STATEMENT_TIMEOUT_SECONDS}
    if name == "sqlite":
        return {"timeout": STATEMENT_TIMEOUT_SECONDS}
    return {}


def _error(exc: Exception) -> EngineError:
    if isinstance(exc, EngineError):
        return exc
    if isinstance(exc, ModuleNotFoundError):
        pkg = next((s["pip"] for s in ENGINES.values() if s["pip"] and s["pip"].split("-")[0] in str(exc)), "")
        hint = f" (pip install {pkg})" if pkg else ""
        return EngineError(f"The database driver is not installed{hint}: {exc}")
    orig = getattr(exc, "orig", None) or exc
    first = str(orig).strip().splitlines()[0] if str(orig).strip() else type(orig).__name__
    return EngineError(redact(first))


def _engine(url: str):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    clean, ssl = _strip_flags(url)
    try:
        return create_engine(clean, poolclass=NullPool, connect_args=_connect_args(clean, ssl))
    except Exception as exc:  # noqa: BLE001
        raise _error(exc) from exc


def _jsonable(value: Any) -> Any:
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


# --------------------------------------------------------------------------- test / introspect
def test(url: str) -> Dict[str, Any]:
    """Version, ``SELECT 1`` and the table list; never raises."""
    from sqlalchemy import inspect, text

    try:
        eng = _engine(url)
    except EngineError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
            version = ""
            try:
                version = str(eng.dialect.server_version_info or "")
                if eng.dialect.name == "sqlite":
                    version = conn.execute(text("select sqlite_version()")).scalar() or version
            except Exception:  # noqa: BLE001
                pass
            tables = sorted(inspect(conn).get_table_names())
        return {"ok": True, "server_version": str(version), "tables": tables, "table_count": len(tables)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(_error(exc))}
    finally:
        eng.dispose()


def introspect(url: str, schema: Optional[str] = None) -> Dict[str, Any]:
    from sqlalchemy import inspect

    eng = _engine(url)
    try:
        with eng.connect() as conn:
            insp = inspect(conn)
            out: Dict[str, Any] = {"tables": []}
            for name in sorted(insp.get_table_names(schema=schema or None))[:200]:
                cols = insp.get_columns(name, schema=schema or None)[:120]
                pk = (insp.get_pk_constraint(name, schema=schema or None) or {}).get("constrained_columns") or []
                out["tables"].append({"name": name, "primary_key": pk,
                                      "columns": [{"name": c["name"], "type": str(c["type"]),
                                                   "nullable": bool(c.get("nullable", True))} for c in cols]})
            return out
    except EngineError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _error(exc) from exc
    finally:
        eng.dispose()


# --------------------------------------------------------------------------- statements
def _strip(sql: str) -> str:
    s = re.sub(r"/\*.*?\*/", " ", sql or "", flags=re.S)
    s = re.sub(r"--[^\n]*", " ", s)
    s = re.sub(r"'(?:[^']|'')*'", "''", s)
    s = re.sub(r'"(?:[^"]|"")*"', '""', s)
    return s.strip()


def classify(sql: str) -> str:
    """read | write | destructive | multiple (conservative)."""
    s = _strip(sql).rstrip(";").strip()
    if not s:
        return "multiple"
    if ";" in s:
        return "multiple"
    low = s.lower()
    first = re.split(r"\s+", low, 1)[0]
    if first in _DDL_START:
        return "destructive"
    if first in _READ_START:
        if _DESTRUCTIVE_WORDS.search(low):
            return "destructive"
        if _WRITE_WORDS.search(low):
            return "write"
        return "read"
    if _DESTRUCTIVE_WORDS.search(low):
        return "destructive"
    return "write"


def bound_parameters(sql: str) -> List[str]:
    s = _strip(sql)
    out: List[str] = []
    for m in re.finditer(r"(?<![:\w]):([A-Za-z_][A-Za-z0-9_]*)", s):
        if m.group(1) not in out:
            out.append(m.group(1))
    return out


def run(url: str, sql: str, params: Optional[Dict[str, Any]] = None, allow_write: bool = False,
        max_rows: int = DEFAULT_MAX_ROWS, dry_run: bool = False) -> Dict[str, Any]:
    from sqlalchemy import text

    kind = classify(sql)
    if kind == "multiple":
        raise EngineError("Run one statement at a time.")
    if kind == "destructive":
        raise EngineError("Statements that change the database structure or permissions are never run.")
    if kind == "write" and not allow_write:
        raise EngineError("This connection is read-only, so the statement was refused because it changes data.")
    if kind == "write" and dry_run:
        return {"kind": kind, "dry_run": True, "rows": [], "row_count": 0, "truncated": False,
                "note": "Not run — this is a dry run and the statement changes data."}
    limit = max(1, min(int(max_rows or DEFAULT_MAX_ROWS), HARD_MAX_ROWS))
    eng = _engine(url)
    try:
        with eng.connect() as conn:
            trans = conn.begin()
            try:
                if kind == "read" and eng.dialect.name == "postgresql":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                result = conn.execute(text(sql), dict(params or {}))
                rows: List[Dict[str, Any]] = []
                truncated = False
                affected = None
                if result.returns_rows:
                    cols = list(result.keys())
                    for i, row in enumerate(result):
                        if i >= limit:
                            truncated = True
                            break
                        rows.append({c: _jsonable(v) for c, v in zip(cols, row)})
                else:
                    affected = result.rowcount
                if kind == "write":
                    trans.commit()
                else:
                    trans.rollback()
            except Exception:
                trans.rollback()
                raise
        out = {"kind": kind, "rows": rows, "row_count": len(rows), "truncated": truncated}
        if affected is not None:
            out["affected_rows"] = affected
        return out
    except EngineError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _error(exc) from exc
    finally:
        eng.dispose()
