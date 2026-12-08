"""REST API for the Databases page and the build dialog's connection form
(``/api/databases``). Writes require ``X-Vault-Token`` when ``VAULT_ADMIN_TOKEN`` is set
(connection URLs live in the vault). The ``/queries`` routes are declared before
``/{ref}`` so they are not captured as a connection name."""
import asyncio
import importlib.util
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.db_connections import engines, queries, store
from app.vault import guard

router = APIRouter(prefix="/databases", tags=["databases"])

_SSL_MODES = ["", "disable", "allow", "prefer", "require", "verify-ca", "verify-full"]
_SCHEMAS = {"postgresql", "mssql"}
_DRIVER_MODULES = {"postgresql": "psycopg2", "mysql": "pymysql", "mariadb": "pymysql", "mssql": "pymssql",
                   "sqlite": "sqlite3"}


class ConnectionForm(BaseModel):
    name: str = ""
    label: Optional[str] = None
    description: Optional[str] = None
    engine: Optional[str] = None
    host: Optional[str] = None
    port: Optional[Any] = None
    database: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    ssl_mode: Optional[str] = None
    schema_name: Optional[str] = None
    options: Optional[Dict[str, Any]] = None
    url: Optional[str] = None
    access: Optional[str] = None
    allowed_tables: Optional[List[str]] = None
    save_untested: bool = False
    origin: Optional[str] = None
    origin_ref: Optional[str] = None


class ConnectionPatch(BaseModel):
    label: Optional[str] = None
    description: Optional[str] = None
    engine: Optional[str] = None
    host: Optional[str] = None
    port: Optional[Any] = None
    database: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    ssl_mode: Optional[str] = None
    schema_name: Optional[str] = None
    options: Optional[Dict[str, Any]] = None
    url: Optional[str] = None
    access: Optional[str] = None
    allowed_tables: Optional[List[str]] = None


class Preview(BaseModel):
    sql: str
    params: Dict[str, Any] = Field(default_factory=dict)


class QueryPatch(BaseModel):
    description: Optional[str] = None
    sql: Optional[str] = None
    input_schema: Optional[Dict[str, Any]] = None
    output_schema: Optional[Dict[str, Any]] = None
    param_map: Optional[Dict[str, str]] = None
    output_path: Optional[str] = None
    max_rows: Optional[int] = None
    returns: Optional[str] = None


def _write_guard(x_vault_token: Optional[str] = Header(default=None)) -> None:
    guard.require_admin(x_vault_token)


async def _call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (store.DatabaseConnectionError, queries.QueryError, engines.EngineError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _engines() -> List[Dict[str, Any]]:
    out = []
    for key, info in engines.ENGINES.items():
        module = _DRIVER_MODULES.get(key, "")
        installed = bool(module) and importlib.util.find_spec(module) is not None
        out.append({"engine": key, "label": info["label"], "default_port": info.get("port"),
                    "supports_schemas": key in _SCHEMAS, "driver_installed": installed, "pip": info.get("pip") or ""})
    return out


def _overview() -> Dict[str, Any]:
    from app.config import settings

    installed = {e["engine"]: e["driver_installed"] for e in _engines()}
    connections = [{**c, "driver_installed": installed.get(c.get("engine"), False)} for c in store.list_connections()]
    return {"connections": connections, "engines": _engines(), "ssl_modes": _SSL_MODES,
            "vault_enabled": bool(getattr(settings, "VAULT_ENABLED", True)), "admin_token_required": guard.required()}


@router.get("")
async def overview() -> Dict[str, Any]:
    return await _call(_overview)


@router.post("/test", dependencies=[Depends(_write_guard)])
async def test_form(form: ConnectionForm) -> Dict[str, Any]:
    return await _call(store.test_form, form.model_dump(exclude_none=True))


@router.post("", dependencies=[Depends(_write_guard)])
async def create(form: ConnectionForm) -> Dict[str, Any]:
    return await _call(store.create, form.model_dump(exclude_none=True))


# ---- query activities (before /{ref})
@router.get("/queries")
async def list_queries(connection: Optional[str] = None) -> Dict[str, Any]:
    rows = await _call(queries.list_queries, connection)
    return {"queries": rows, "count": len(rows)}


@router.patch("/queries/{name}", dependencies=[Depends(_write_guard)])
async def update_query(name: str, body: QueryPatch) -> Dict[str, Any]:
    return await _call(queries.update, name, body.model_dump(exclude_unset=True))


@router.delete("/queries/{name}", dependencies=[Depends(_write_guard)])
async def delete_query(name: str) -> Dict[str, Any]:
    if not await _call(queries.delete, name):
        raise HTTPException(status_code=404, detail=f"There is no query activity '{name}'.")
    return {"deleted": name}


# ---- one connection
def _detail(ref: str) -> Dict[str, Any]:
    conn = store.get(ref, with_schema=True)
    if conn is None:
        raise LookupError(f"There is no database connection '{ref}'.")
    conn["queries"] = queries.list_queries(conn["name"])
    return conn


@router.get("/{ref}")
async def get_connection(ref: str) -> Dict[str, Any]:
    return await _call(_detail, ref)


@router.patch("/{ref}", dependencies=[Depends(_write_guard)])
async def update_connection(ref: str, body: ConnectionPatch) -> Dict[str, Any]:
    return await _call(store.update, ref, body.model_dump(exclude_unset=True))


@router.delete("/{ref}", dependencies=[Depends(_write_guard)])
async def delete_connection(ref: str) -> Dict[str, Any]:
    if not await _call(store.delete, ref):
        raise HTTPException(status_code=404, detail=f"There is no database connection '{ref}'.")
    return {"deleted": ref}


@router.post("/{ref}/test", dependencies=[Depends(_write_guard)])
async def retest(ref: str) -> Dict[str, Any]:
    return await _call(store.test_saved, ref)


def _preview(ref: str, sql: str, params: Dict[str, Any]) -> Dict[str, Any]:
    url = store.url_for(ref)
    res = engines.run(url, sql, params, allow_write=False, max_rows=50)
    return {"kind": "read", "columns": res.get("columns") or [], "rows": res.get("rows") or [],
            "row_count": res.get("row_count", len(res.get("rows") or [])), "truncated": bool(res.get("truncated"))}


@router.post("/{ref}/preview")
async def preview(ref: str, body: Preview) -> Dict[str, Any]:
    return await _call(_preview, ref, body.sql, body.params)
