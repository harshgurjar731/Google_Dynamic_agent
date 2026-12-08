"""Tool registry and router.

Holds every tool an agent can be given: built-in tools (executed server-side by
``providers/google/agent_runtime.py``), native backend function tools, and dynamic
tools from the Tool Service. Resolves tool keys into agent tool specs and routes each
call through: native in-process -> database query activities -> bundled deployment
code -> the Docker Tool Service -> MCP. Every call goes through the rules gate and is
traced.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Dict, List, Optional

from sqlalchemy import create_engine, inspect as sa_inspect, text
from sqlalchemy.orm import sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)

DOMAIN_SEARCH_TOOL = "search_domain_knowledge"
LEGACY_RETRIEVAL_TOOLS = ("query_industry_knowledge", "query_knowledge_graph")

CURRENT_AGENT: ContextVar[Optional[str]] = ContextVar("current_agent", default=None)
TOOL_CALL_LOG: ContextVar[Optional[List[Dict[str, Any]]]] = ContextVar("tool_call_log", default=None)

BUILTIN_TOOLS: Dict[str, Dict[str, Any]] = {
    "web_search": {"type": "web_search"},
    "code_interpreter": {"type": "code_interpreter"},
    "image_generation": {"type": "image_generation"},
    "document_library": {"type": "document_library"},
}

FUNCTION_TOOLS: Dict[str, Dict[str, Any]] = {
    "execute_sql_query": {
        "type": "function",
        "function": {
            "name": "execute_sql_query",
            "description": "Execute a SQL query against the database. Can be used for SELECT to fetch data or "
                           "INSERT/UPDATE/DELETE to modify data.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "The SQL query to execute."}},
                "required": ["query"],
            },
        },
    },
    "get_database_schema": {
        "type": "function",
        "function": {
            "name": "get_database_schema",
            "description": "Get the schema of the database: its tables and their columns.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    DOMAIN_SEARCH_TOOL: {
        "type": "function",
        "function": {
            "name": DOMAIN_SEARCH_TOOL,
            "description": (
                "Search the knowledge graph built from the user's documents: entities, how they relate, and the "
                "facts attached to them, with the passages they came from. Use this for how things in the user's "
                "documents relate to each other and what is known about them; use the document_library tool when "
                "you need a passage's exact wording. Cite what you use. Mark any figure or claim that is not "
                "backed by a source returned here as \"(unverified)\"."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look up, in plain words."},
                    "library_id": {"type": "string",
                                   "description": "Optional: search only this document library."},
                    "hops": {"type": "integer", "description": "How far to follow relationships (1-3, default 2)."},
                    "limit": {"type": "integer", "description": "Maximum results (1-30, default 12)."},
                },
                "required": ["query"],
            },
        },
    },
}

NATIVE_EXECUTORS: Dict[str, Callable[..., Any]] = {}

try:  # database connection tools (query_database, describe_database)
    from app.db_connections import tools as _db_tools

    FUNCTION_TOOLS.update(_db_tools.TOOL_SPECS)
    NATIVE_EXECUTORS.update(_db_tools.EXECUTORS)
except Exception as exc:  # noqa: BLE001 - optional package
    logger.debug("database connection tools unavailable: %s", exc)

ALL_TOOLS: Dict[str, Dict[str, Any]] = {**BUILTIN_TOOLS, **FUNCTION_TOOLS}
AVAILABLE_TOOL_KEYS: List[str] = list(ALL_TOOLS)
_dynamic_tool_schemas: Dict[str, Dict[str, Any]] = {}
_mcp_published_tools: Dict[str, bool] = {}


# --------------------------------------------------------------------------- native executors
_sql_session_factory = None


def _sql_tools_session():
    global _sql_session_factory
    url = getattr(settings, "SQL_TOOLS_DATABASE_URL", "") or ""
    if not url:
        from app.database import SessionLocal

        if SessionLocal is None:
            raise RuntimeError("the database is not available")
        return SessionLocal()
    if _sql_session_factory is None:
        _sql_session_factory = sessionmaker(bind=create_engine(url, pool_pre_ping=True))
    return _sql_session_factory()


def _jsonable(v: Any) -> Any:
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


def _execute_sql_query(query: str = "", **_: Any) -> str:
    if not (query or "").strip():
        return "Database error: no query was given."
    db = _sql_tools_session()
    try:
        result = db.execute(text(query))
        if result.returns_rows:
            cols = list(result.keys())
            rows = [{c: _jsonable(v) for c, v in zip(cols, row)} for row in result.fetchall()]
            return json.dumps(rows, default=str)
        db.commit()
        return f"Executed SQL query: {query} (Success)"
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return f"Database error: {exc}"
    finally:
        db.close()


def _execute_get_database_schema(**_: Any) -> str:
    db = _sql_tools_session()
    try:
        bind = db.get_bind()
        if bind.dialect.name == "sqlite":
            rows = db.execute(text("SELECT sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL")).fetchall()
            return "\n\n".join(r[0] for r in rows) or "The database has no tables."
        insp = sa_inspect(bind)
        parts = []
        for table in insp.get_table_names():
            cols = ", ".join(f"{c['name']} {c['type']}" for c in insp.get_columns(table))
            parts.append(f"{table}({cols})")
        return "\n".join(parts) or "The database has no tables."
    except Exception as exc:  # noqa: BLE001
        return f"Database error: {exc}"
    finally:
        db.close()


def _clamp(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


async def _execute_domain_search(query: str = "", library_id: Optional[str] = None, hops: Any = None,
                                 limit: Any = None, **_ignored: Any) -> str:
    """``domain`` from an older agent arrives in ``_ignored`` and is not used."""
    if not (query or "").strip():
        return "Error: search_domain_knowledge needs a query."
    hops_n = _clamp(hops, 1, 3, 2)
    limit_n = _clamp(limit, 1, 30, 12)
    try:
        from app.dependencies import get_ai_client
        from app.progress import stage
        from app.rag import domain_search, scope

        client = get_ai_client()
        if library_id:
            libraries = [library_id]
            scope_note = f"Searched library {library_id}."
        else:
            agent_id = CURRENT_AGENT.get()
            libraries = await asyncio.to_thread(scope.resolve, client, agent_id)
            scope_note = ("Searched this agent's document libraries." if libraries
                          else "Searched every document library.")
        with stage(f"Searching domain knowledge: {query[:60]}"):
            result = domain_search.search(client, query, libraries or None, None, hops=hops_n, limit=limit_n)
            if inspect.isawaitable(result):
                result = await result
        return domain_search.render(result, scope_note)
    except Exception as exc:  # noqa: BLE001
        return ("Domain knowledge is unavailable right now (" + str(exc)[:200] + "). Use the document library "
                "tool instead, and mark anything you state from your own knowledge with \"(unverified)\".")


NATIVE_EXECUTORS.update({
    "execute_sql_query": _execute_sql_query,
    "get_database_schema": _execute_get_database_schema,
    DOMAIN_SEARCH_TOOL: _execute_domain_search,
})


# --------------------------------------------------------------------------- dynamic tools
def _register_dynamic(name: str, schema: Dict[str, Any]) -> None:
    if name in NATIVE_EXECUTORS or name in BUILTIN_TOOLS:
        return  # a native tool with the same name wins
    _dynamic_tool_schemas[name] = schema
    ALL_TOOLS[name] = schema
    if name not in AVAILABLE_TOOL_KEYS:
        AVAILABLE_TOOL_KEYS.append(name)


def _unregister_dynamic(name: str) -> None:
    _dynamic_tool_schemas.pop(name, None)
    _mcp_published_tools.pop(name, None)
    if name not in FUNCTION_TOOLS and name not in BUILTIN_TOOLS:
        ALL_TOOLS.pop(name, None)
        if name in AVAILABLE_TOOL_KEYS:
            AVAILABLE_TOOL_KEYS.remove(name)


def _schema_of(tool: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    schema = tool.get("schema") or tool.get("openai_schema") or tool.get("tool_schema")
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except ValueError:
            return None
    if not isinstance(schema, dict):
        params = tool.get("parameters") or tool.get("input_schema")
        if not isinstance(params, dict):
            return None
        schema = {"name": tool.get("name"), "description": tool.get("description") or "", "parameters": params}
    if schema.get("type") != "function":
        schema = {"type": "function", "function": schema}
    fn = schema["function"]
    fn.setdefault("name", tool.get("name"))
    return schema


async def refresh_dynamic_tools() -> int:
    from app.services import bundled_tools

    if bundled_tools.enabled():
        for name, schema in bundled_tools.schemas().items():
            _register_dynamic(name, schema)
        return len(_dynamic_tool_schemas)
    from app.services.tool_resolver import tool_resolver

    tools = await tool_resolver.list_tools()
    if not tools:
        return len(_dynamic_tool_schemas)  # empty means unreachable: keep what we have
    live = set()
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        status = (tool.get("status") or "").lower()
        if status and status not in ("approved", "active"):
            continue
        if tool.get("is_active") is False:
            continue
        name = tool.get("name")
        schema = _schema_of(tool)
        if not name or not schema:
            continue
        live.add(name)
        _register_dynamic(name, schema)
        _mcp_published_tools[name] = bool(tool.get("mcp_published") or tool.get("published_to_mcp"))
    for name in list(_dynamic_tool_schemas):
        if name not in live:
            _unregister_dynamic(name)
    return len(_dynamic_tool_schemas)


def is_mcp_published(name: str) -> bool:
    return bool(_mcp_published_tools.get(name))


# --------------------------------------------------------------------------- specs for agents
def _is_usable_tool_spec(spec: Any) -> bool:
    if not isinstance(spec, dict):
        return False
    if spec.get("type") != "function":
        return bool(spec.get("type"))
    fn = spec.get("function") or {}
    params = fn.get("parameters")
    return bool(fn.get("name")) and isinstance(params, dict) and params.get("type") == "object" \
        and isinstance(params.get("properties"), dict)


def get_tools(tool_keys: Optional[List[str]] = None, document_library_ids: Optional[List[str]] = None,
              connectors: Optional[List[Any]] = None) -> List[Dict[str, Any]]:
    specs: List[Dict[str, Any]] = []
    for key in tool_keys or []:
        if not key:
            continue
        if key.startswith("document_library:"):
            ids = [i.strip() for i in key.split(":", 1)[1].split(",") if i.strip()]
            if ids:
                specs.append({"type": "document_library", "library_ids": ids})
            continue
        if key == "document_library":
            if document_library_ids:
                specs.append({"type": "document_library", "library_ids": list(document_library_ids)})
            else:
                logger.info("document_library requested without libraries; skipped")
            continue
        spec = ALL_TOOLS.get(key)
        if spec is None or not _is_usable_tool_spec(spec):
            logger.warning("Tool '%s' is unknown or has an unusable schema; skipped", key)
            continue
        specs.append(json.loads(json.dumps(spec)))
    if connectors:
        from app.services.connector_service import build_connector_tool_specs

        specs.extend(build_connector_tool_specs(connectors))
    return specs


def describe_tool(key: str) -> str:
    spec = ALL_TOOLS.get(key) or {}
    if spec.get("type") == "function":
        return (spec.get("function") or {}).get("description") or key
    return {
        "web_search": "Search the web for current information.",
        "code_interpreter": "Run Python code for calculations and data analysis.",
        "image_generation": "Generate images from a description.",
        "document_library": "Search the user's uploaded documents for passages and their wording.",
    }.get(key, key)


def get_tool_descriptions() -> str:
    return "\n".join(f"- {k}: {describe_tool(k)}" for k in AVAILABLE_TOOL_KEYS)


# --------------------------------------------------------------------------- routing
def _tool_tier(name: str) -> str:
    if name in NATIVE_EXECUTORS:
        return "native"
    try:
        from app.db_connections import queries

        if queries.is_query_tool(name):
            return "database"
    except Exception:  # noqa: BLE001
        pass
    if ":" in name:
        return "mcp"
    try:
        from app.services import bundled_tools

        if bundled_tools.enabled():
            return "bundled"
    except Exception:  # noqa: BLE001
        pass
    return "dynamic"


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return str(value)


def _wrapped(res: Dict[str, Any]) -> str:
    if isinstance(res, dict) and res.get("error"):
        return f"Error: {res['error']}"
    if isinstance(res, dict) and "result" in res:
        return _as_text(res["result"])
    return _as_text(res)


async def _route_tool(name: str, arguments: Dict[str, Any], version: Any = None) -> str:
    from app.rules import runtime as rules_runtime

    refusal = rules_runtime.guard_tool_call(name, arguments)
    if refusal:
        return refusal
    # 1. native
    fn = NATIVE_EXECUTORS.get(name)
    if fn is not None:
        try:
            res = fn(**arguments)
            if inspect.isawaitable(res):
                res = await res
            return _as_text(res)
        except TypeError as exc:
            return f"Error: bad arguments for {name}: {exc}"
        except Exception as exc:  # noqa: BLE001
            return f"Error: {type(exc).__name__}: {exc}"
    # 1b. saved database query activities
    try:
        from app.db_connections import queries

        if queries.is_query_tool(name):
            res = await asyncio.to_thread(queries.execute, name, arguments)
            return _as_text(res)
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        return f"Error: {type(exc).__name__}: {exc}"
    # 2. bundled deployment code
    from app.services import bundled_tools

    if ":" not in name and bundled_tools.enabled():
        res = await asyncio.to_thread(bundled_tools.execute, name, arguments, version)
        return _wrapped(res)
    # 3. dynamic (Tool Service); unknown names are treated as dynamic
    from app.services.tool_resolver import tool_resolver

    if ":" not in name:
        res = await tool_resolver.execute_tool(name, arguments, version)
        return _wrapped(res)
    # 4. MCP server:tool
    server, tool = name.split(":", 1)
    if server and tool:
        from app.services.workflow_engine import dry_run

        if dry_run.active():
            return json.dumps({"dry_run": True, "tool": name, "would_send": arguments,
                               "note": "Not called — this is a dry run."})
        res = await tool_resolver.execute_mcp_tool(server, tool, arguments)
        return _wrapped(res)
    return f"Tool '{name}' not found"


def _failed(text_: str) -> bool:
    low = (text_ or "").lower()
    if low.startswith("error") or low.startswith("blocked by rule"):
        return True
    if low.startswith("tool '") and "not found" in low:
        return True
    return '"status": "error"' in low


async def execute_tool(name: str, arguments: Optional[Dict[str, Any]] = None, version: Any = None) -> str:
    from app.observability import tracing

    args = dict(arguments or {})
    tier = _tool_tier(name)
    attrs = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name,
             "gen_ai.tool.call.arguments": args, "app.tool.tier": tier}
    if version not in (None, ""):
        attrs["app.tool.version"] = str(version)
    error: Optional[str] = None
    with tracing.span(f"execute_tool {name}", kind="tool", attrs=attrs) as span:
        try:
            result = await _route_tool(name, args, version)
        except Exception as exc:  # noqa: BLE001 - never raised to the model loop
            result = f"Error: {type(exc).__name__}: {exc}"
        if _failed(result):
            error = result[:500]
            tracing.mark_error(span, error)
        tracing.set_attrs(span, {"gen_ai.tool.call.result": result[:4000]})
    log = TOOL_CALL_LOG.get()
    if log is not None:
        log.append({"tool": name, "tier": tier, "arguments": args, "result": result[:2000], "error": error})
    return result
