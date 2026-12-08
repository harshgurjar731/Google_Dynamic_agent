"""Builds a self-contained deployment package (a zip) for one workflow.

The package runs that workflow's Temporal worker on another machine or Google Cloud
project with no Tool Service: the backend source, the approved code of every
dynamic tool, the agents' knowledge and rules, the compiled workflow, Docker
Compose (with Neo4j and/or PostgreSQL when needed), a ``.env`` template (or a
filled ``.env``) and a README.

It refuses rather than ships a package that cannot run: every problem is collected
into one ``PackagingError``. Connector credentials are workspace-bound and never
exported; the manifest offers a checklist and setup fields instead. The workspace's
service-account key (``GOOGLE_SA_JSON_B64``) is written only when the user opts in
(``setup.env`` carries it); the template always leaves it blank.
"""
from __future__ import annotations

import ast
import base64
import io
import json
import logging
import os
import re
import secrets as pysecrets
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from app.services.workflow_engine.models import (DeploymentAgentSpec, DeploymentConnectorRef, DeploymentDatabaseRef,
                                                 DeploymentDynamicTool, DeploymentManifest, DeploymentSetup,
                                                 DeploymentSetupField, DeploymentSqlSetup, StepType, WorkflowDefinition)

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_TEMPLATES = Path(__file__).resolve().parent / "deploy_templates"

_EXCLUDE_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules", "dynamic_tools", "db", "deploy_templates", "bundled_tools", ".pytest_cache", ".mypy_cache"}
_EXCLUDE_FILES = {".env", "sql_app.db"}
_EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".secret")

_TOOL_REQUIREMENTS = {"requests": "requests", "pandas": "pandas", "numpy": "numpy", "bs4": "beautifulsoup4", "lxml": "lxml"}
_SQL_SCHEMES = ("postgresql", "postgres", "mysql", "mariadb", "sqlite")
_DB_URL_EXAMPLES = {
    "postgresql": "postgresql+psycopg2://user:password@host:5432/db",
    "mysql": "mysql+pymysql://user:password@host:3306/db",
    "mariadb": "mysql+pymysql://user:password@host:3306/db",
    "mssql": "mssql+pymssql://user:password@host:1433/db",
    "sqlite": "sqlite:////data/file.db",
}
_GRAPH_TOOLS = {"knowledge_graph", "search_domain_knowledge"}
_SQL_NATIVE_TOOLS = {"execute_sql", "sql_query", "query_sql"}
_DB_AGENT_TOOLS = {"query_database", "describe_database"}


class PackagingError(ValueError):
    """The workflow cannot be packaged; the message names every problem."""


# --------------------------------------------------------------------------- helpers
def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", str(text or "")).strip("_").upper() or "X"


def _tool_tables() -> Tuple[Set[str], Set[str]]:
    """The fixed native tables (never ALL_TOOLS: dynamic tools are added there at run time)."""
    try:
        from app.services import tool_registry

        fn = set((getattr(tool_registry, "FUNCTION_TOOLS", {}) or {}).keys())
        bi = set((getattr(tool_registry, "BUILTIN_TOOLS", {}) or {}).keys())
        return fn, bi
    except Exception:
        return set(), {"web_search", "code_interpreter", "image_generation", "document_library"}


def _is_native(name: str) -> bool:
    fn, bi = _tool_tables()
    return name in fn or name in bi


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _plain(obj: Any) -> Any:
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else obj


def _ctx(client: Any) -> Any:
    ctx = getattr(client, "ctx", None)
    if ctx is not None:
        return ctx
    from app.providers.context import current_context

    return current_context()


def _tool_service_url() -> str:
    from app.config import settings

    return str(settings.TOOL_SERVICE_URL).rstrip("/")


# --------------------------------------------------------------------------- agents
def _load_agent(client: Any, ref: str) -> Optional[Dict[str, Any]]:
    try:
        return _plain(client.agents.get(agent_id=ref))
    except Exception:
        pass
    try:
        page = 0
        while page < 50:
            items = client.agents.list(page=page, page_size=100) or []
            for a in items:
                a = _plain(a)
                if a.get("name") == ref or a.get("id") == ref:
                    return a
            if len(items) < 100:
                break
            page += 1
    except Exception as exc:
        logger.info("agent lookup %s failed: %s", ref, exc)
    return None


def _agent_tools(agent: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(tool_defs without connectors, connector tool entries)."""
    defs, conns = [], []
    for t in agent.get("tools") or []:
        t = _plain(t)
        if not isinstance(t, dict):
            continue
        if t.get("type") == "connector" or t.get("connector_id"):
            conns.append(t)
        else:
            defs.append(t)
    return defs, conns


def _function_name(tool: Dict[str, Any]) -> Optional[str]:
    fn = tool.get("function") if isinstance(tool.get("function"), dict) else None
    return (fn or {}).get("name") or tool.get("name") or (tool.get("type") if tool.get("type") not in ("function", "connector") else None)


# --------------------------------------------------------------------------- manifest
class _Collector:
    def __init__(self) -> None:
        self.problems: List[str] = []
        self.wanted: Dict[str, Optional[str]] = {}  # dynamic tool -> pinned version (None = any)
        self.native: Set[str] = set()
        self.connectors: Dict[Tuple[str, Optional[str]], List[str]] = {}
        self.databases: Dict[str, Dict[str, Any]] = {}
        self.uses_graph = False
        self.graph_library_ids: Set[str] = set()

    def want(self, name: str, version: Optional[str], why: str) -> None:
        if not name:
            return
        if ":" in name:
            self.problems.append(f"{why} uses the MCP tool '{name}', which runs through the Tool Service and cannot be packaged.")
            return
        if _is_native(name):
            self.native.add(name)
            if name in _GRAPH_TOOLS:
                self.uses_graph = True
            return
        if name in self.wanted and self.wanted[name] and version and self.wanted[name] != version:
            self.problems.append(f"{why} pins '{name}' to version {version}, another step pins {self.wanted[name]}.")
            return
        self.wanted[name] = version or self.wanted.get(name)

    def use_database(self, conn: str, used_by: str, query: Optional[str] = None) -> None:
        entry = self.databases.setdefault(conn, {"used_by": [], "queries": []})
        if used_by not in entry["used_by"]:
            entry["used_by"].append(used_by)
        if query and query not in entry["queries"]:
            entry["queries"].append(query)


def _known_connections() -> List[str]:
    try:
        from app.db_connections import store as db_store  # type: ignore

        return [c.get("name") if isinstance(c, dict) else getattr(c, "name", "") for c in db_store.list_connections()]
    except Exception:
        return []


def _query_connection(name: str) -> Optional[str]:
    try:
        from app.db_connections import queries as db_queries  # type: ignore

        q = db_queries.get_by_tool_name(name) if hasattr(db_queries, "get_by_tool_name") else db_queries.get(name)
        if q is None:
            return None
        return _get(q, "connection") or _get(q, "connection_name")
    except Exception:
        return None


def _resolve_dynamic_tools(wanted: Dict[str, Optional[str]]) -> List[DeploymentDynamicTool]:
    import httpx

    if not wanted:
        return []
    base = _tool_service_url()
    problems: List[str] = []
    out: List[DeploymentDynamicTool] = []
    try:
        with httpx.Client(timeout=30.0) as http:
            http.get(f"{base}/health").raise_for_status()
            for name, pinned in sorted(wanted.items()):
                try:
                    r = http.get(f"{base}/tools/{name}/versions")
                    if r.status_code == 404:
                        problems.append(f"the tool '{name}' does not exist")
                        continue
                    r.raise_for_status()
                    versions = r.json()
                    versions = versions.get("versions", versions) if isinstance(versions, dict) else versions
                except httpx.HTTPError as exc:
                    problems.append(f"the tool '{name}' could not be read ({exc})")
                    continue
                pick = None
                for v in versions or []:
                    if pinned and str(v.get("version")) == str(pinned):
                        pick = v
                        break
                    if not pinned and (v.get("is_active") or v.get("status") == "approved"):
                        pick = v
                        break
                if pick is None:
                    problems.append(f"the tool '{name}'" + (f" has no version {pinned}" if pinned else " has no active version"))
                    continue
                if (pick.get("status") or "approved") != "approved":
                    problems.append(f"the tool '{name}' version {pick.get('version')} is not approved")
                    continue
                code = pick.get("source_code") or pick.get("code") or ""
                if not code.strip():
                    problems.append(f"the tool '{name}' has no source code")
                    continue
                spec = pick.get("spec") or {}
                out.append(DeploymentDynamicTool(
                    name=name, schema=pick.get("schema") or pick.get("tool_schema") or {}, source_code=code,
                    hash=pick.get("hash"), version=str(pick.get("version") or "") or None, version_no=pick.get("version_no"),
                    purpose=pick.get("purpose"), output_schema=pick.get("output_schema"),
                    secrets=list(spec.get("secrets") or pick.get("secrets") or []), requirements=_requirements_of(code),
                ))
    except httpx.HTTPError as exc:
        raise PackagingError(f"Cannot package this workflow: the Tool Service is not reachable ({exc}).") from exc
    if problems:
        raise PackagingError("Cannot package this workflow: " + "; ".join(problems) + ".")
    return out


def _requirements_of(code: str) -> List[str]:
    reqs: Set[str] = set()
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    for node in ast.walk(tree):
        names: List[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module]
        for n in names:
            top = n.split(".")[0]
            if top in _TOOL_REQUIREMENTS:
                reqs.add(_TOOL_REQUIREMENTS[top])
    return sorted(reqs)


def _auth_kind(conn: Dict[str, Any]) -> str:
    t = (conn.get("auth_type") or "none").lower()
    if t in ("oauth2", "oauth"):
        return "oauth2"
    if t in ("none", ""):
        return "none"
    return "bearer"


def _describe_connectors(client: Any, refs: Dict[Tuple[str, Optional[str]], List[str]]) -> List[DeploymentConnectorRef]:
    from app.providers.google import connectors

    out: List[DeploymentConnectorRef] = []
    problems: List[str] = []
    for (ref, creds), used_by in sorted(refs.items(), key=lambda kv: kv[0][0]):
        try:
            c = connectors.get_connector(_ctx(client), ref)
        except Exception as exc:
            problems.append(f"the connector '{ref}' could not be read ({getattr(exc, 'message', exc)})")
            continue
        kind = _auth_kind(c)
        slug = _slug(c["name"])
        keys = []
        if kind == "bearer":
            keys = [f"CONNECTOR_{slug}_TOKEN"]
        elif kind == "oauth2" and not c.get("is_directory"):
            keys = [f"CONNECTOR_{slug}_CLIENT_ID", f"CONNECTOR_{slug}_CLIENT_SECRET"]
        out.append(DeploymentConnectorRef(
            connector_id=c["id"], connector_name=c["name"], credentials_name=creds, is_directory=bool(c.get("is_directory")),
            server=c.get("server"), description=c.get("description") or "", auth=kind, used_by=sorted(set(used_by)), env_keys=keys,
        ))
    if problems:
        raise PackagingError("Cannot package this workflow: " + "; ".join(problems) + ".")
    return out


def _vault_has(name: str) -> bool:
    try:
        from app.vault import store as vault  # type: ignore

        return vault.get_secret(name) is not None
    except Exception:
        return False


def _setup_fields(workflow_name: str, tools: List[DeploymentDynamicTool], connectors_: List[DeploymentConnectorRef], uses_graph: bool) -> List[DeploymentSetupField]:
    fields = [
        DeploymentSetupField(key="GOOGLE_SA_JSON_B64", label="Google service-account key (base64 JSON)", secret=True, required=True, group="worker",
                             help="The service-account key of the Google Cloud project the worker runs agents on, base64-encoded (base64 -w0 key.json)."),
        DeploymentSetupField(key="DEPLOYMENT_NAME", label="Task queue", default=f"{workflow_name}-worker", group="worker",
                             help="The Temporal task queue this worker polls. It must differ from every other worker's."),
    ]
    seen: Set[str] = set()
    for t in tools:
        for s in t.secrets:
            if s in seen:
                continue
            seen.add(s)
            fields.append(DeploymentSetupField(key=s, label=s, secret=True, group="tool", in_vault=_vault_has(s), help=f"Secret used by the tool '{t.name}'."))
    for c in connectors_:
        for k in c.env_keys:
            label = "access token" if k.endswith("_TOKEN") else ("OAuth client id" if k.endswith("_CLIENT_ID") else "OAuth client secret")
            fields.append(DeploymentSetupField(key=k, label=f"{c.connector_name} {label}", secret=not k.endswith("_CLIENT_ID"), group="connector",
                                               help=f"Used by {', '.join(c.used_by) or 'the workflow'}."))
    if uses_graph:
        fields.append(DeploymentSetupField(key="NEO4J_PASSWORD", label="Neo4j password", secret=True, required=False, group="worker",
                                           help="Blank generates one. It is set on the first start only."))
    return fields


def _describe_databases(uses: Dict[str, Dict[str, Any]]) -> List[DeploymentDatabaseRef]:
    if not uses:
        return []
    try:
        from app.db_connections import engines, store as db_store  # type: ignore
    except ImportError as exc:
        raise PackagingError(f"Cannot package this workflow: database connections are unavailable ({exc}).") from exc
    out: List[DeploymentDatabaseRef] = []
    for name in sorted(uses):
        conn = db_store.get_connection(name) if hasattr(db_store, "get_connection") else None
        if conn is None:
            raise PackagingError(f"The workflow uses the database connection '{name}', which no longer exists — connect it again on the Databases page.")
        engine = _get(conn, "engine") or ""
        spec = (getattr(engines, "ENGINES", {}) or {}).get(engine, {})
        out.append(DeploymentDatabaseRef(
            name=name, label=_get(conn, "label") or name, engine=engine, engine_label=_get(spec, "label") or engine,
            host=_get(conn, "host") or "", database=_get(conn, "database") or "", access=_get(conn, "access") or "read_only",
            secret_name=_get(conn, "secret_name") or f"DB_{_slug(name)}_URL", pip=_get(spec, "pip") or "",
            used_by=sorted(uses[name]["used_by"]), queries=[{"name": q} for q in uses[name]["queries"]],
        ))
    return out


def _database_fields(databases: List[DeploymentDatabaseRef]) -> List[DeploymentSetupField]:
    fields = []
    for d in databases:
        example = _DB_URL_EXAMPLES.get(d.engine, "driver://user:password@host:port/db")
        access = "read-write" if d.access == "read_write" else "read-only"
        fields.append(DeploymentSetupField(
            key=d.secret_name, label=f"{d.label} — connection URL", secret=True, required=True, group="database", in_vault=True,
            help=(f"{d.engine_label or d.engine} database {d.database or d.name} ({access}), used by {', '.join(d.used_by)}. "
                  f"SQLAlchemy URL, for example {example}. The platform's vault holds the one this was built with."),
        ))
    return fields


def build_deployment_manifest(workflow: WorkflowDefinition, client: Any) -> DeploymentManifest:
    col = _Collector()
    agents: List[DeploymentAgentSpec] = []
    known_conns = None
    for step in workflow.steps:
        cfg = step.config or {}
        t = step.type.value if isinstance(step.type, StepType) else str(step.type)
        if t == "agent":
            ref = cfg.get("agent_id") or cfg.get("agent_name")
            if not ref:
                continue
            agent = _load_agent(client, ref)
            if agent is None:
                col.problems.append(f"Step '{step.id}' uses the agent '{ref}', which no longer exists.")
                continue
            defs, conn_tools = _agent_tools(agent)
            for d in defs:
                name = _function_name(d)
                if name:
                    col.want(name, None, f"Agent '{agent.get('name')}'")
                    if name in _GRAPH_TOOLS:
                        col.uses_graph = True
                    if name in _DB_AGENT_TOOLS:
                        known_conns = known_conns if known_conns is not None else _known_connections()
                        try:
                            from app.db_connections import portable  # type: ignore

                            for conn in portable.connections_in_text(agent.get("instructions") or "", known_conns):
                                col.use_database(conn, f"agent '{agent.get('name')}'")
                        except Exception:
                            pass
            meta = agent.get("metadata") or {}
            for lib in (meta.get("graph_library_ids") or meta.get("library_ids") or []):
                col.graph_library_ids.add(lib)
            conn_refs = []
            for ct in conn_tools:
                cid = ct.get("connector_id") or ct.get("id")
                cname = ct.get("connector_name") or cid
                col.connectors.setdefault((cname, ct.get("credentials_name")), []).append(f"agent '{agent.get('name')}'")
                conn_refs.append({"connector_name": cname, "tool_configuration": ct.get("tool_configuration")})
            agents.append(DeploymentAgentSpec(
                source_agent_id=agent.get("id"), name=agent.get("name") or ref, model=agent.get("model"),
                description=agent.get("description") or "", instructions=agent.get("instructions") or "",
                tier=(agent.get("metadata") or {}).get("tier") or step.tier, tool_defs=defs,
                connector_ids=[c["connector_name"] for c in conn_refs], connectors=conn_refs,
            ))
        elif t == "tool":
            name = cfg.get("tool_name") or ""
            if name.startswith("dbq_"):
                conn = _query_connection(name)
                if not conn:
                    col.problems.append(f"Step '{step.id}' runs the database query activity '{name}', which no longer exists.")
                else:
                    col.use_database(conn, f"step '{step.id}'", name)
                continue
            col.want(name, cfg.get("tool_version"), f"Step '{step.id}'")
        elif t == "connector":
            ref = cfg.get("connector_name") or cfg.get("connector_id")
            if ref:
                col.connectors.setdefault((ref, cfg.get("credentials_name")), []).append(f"step '{step.id}'")
    if col.problems:
        raise PackagingError("Cannot package this workflow: " + " ".join(col.problems))
    dynamic = _resolve_dynamic_tools(col.wanted)
    connectors_ = _describe_connectors(client, col.connectors)
    databases = _describe_databases(col.databases)
    return DeploymentManifest(
        workflow_name=workflow.name, description=workflow.description or "", agents=agents, native_tools=sorted(col.native),
        dynamic_tools=dynamic, connectors=connectors_, uses_knowledge_graph=col.uses_graph,
        graph_library_ids=sorted(col.graph_library_ids), uses_sql_tools=bool(col.native & _SQL_NATIVE_TOOLS), databases=databases,
        setup=_setup_fields(workflow.name, dynamic, connectors_, col.uses_graph) + _database_fields(databases),
        generated_at=datetime.now(timezone.utc),
    )


# --------------------------------------------------------------------------- package
def _sql_setup(manifest: DeploymentManifest, setup: Optional[DeploymentSetup]) -> Optional[DeploymentSqlSetup]:
    if not manifest.uses_sql_tools:
        return None
    sql = (setup.sql if setup and setup.sql else None) or DeploymentSqlSetup(mode="container")
    if sql.mode == "external":
        url = (sql.url or "").strip()
        scheme = url.split(":", 1)[0].split("+", 1)[0].lower() if ":" in url else ""
        if scheme not in _SQL_SCHEMES:
            raise PackagingError("The external SQL database URL must start with postgresql://, mysql://, mariadb:// or sqlite://.")
        if url.startswith("mysql://"):
            url = "mysql+pymysql://" + url[len("mysql://"):]
        sql = DeploymentSqlSetup(mode="external", url=url, seed_sql=sql.seed_sql)
    return sql


def _name_based_definition(workflow: WorkflowDefinition, manifest: DeploymentManifest) -> WorkflowDefinition:
    by_id = {a.source_agent_id: a.name for a in manifest.agents if a.source_agent_id}
    wf = workflow.model_copy(deep=True)
    for step in wf.steps:
        cfg = dict(step.config or {})
        if cfg.get("agent_id") in by_id:
            cfg["agent_id"] = by_id[cfg["agent_id"]]
        step.config = cfg
    return wf


def _backend_files() -> Iterable[Tuple[Path, str]]:
    for root, dirs, files in os.walk(_BACKEND_DIR):
        dirs[:] = [d for d in dirs if d not in _EXCLUDE_DIRS]
        for f in files:
            if f in _EXCLUDE_FILES or f.endswith(_EXCLUDE_SUFFIXES):
                continue
            p = Path(root) / f
            yield p, "backend/" + p.relative_to(_BACKEND_DIR).as_posix()


def _env_value(key: str, setup: Optional[DeploymentSetup], passwords: Dict[str, str], defaults: Dict[str, str]) -> str:
    if setup and key in setup.env:
        return setup.env[key]
    return passwords.get(key, defaults.get(key, ""))


def _vault_fill(manifest: DeploymentManifest, values: Dict[str, str]) -> None:
    keys = [f.key for f in manifest.setup if f.group in ("tool", "database") and f.in_vault and not values.get(f.key)]
    if not keys:
        return
    try:
        from app.vault import store as vault  # type: ignore

        res = vault.resolve(keys, consumer=f"deployment:{manifest.workflow_name}", actor="system")
        for k, v in (getattr(res, "values", None) or {}).items():
            if v:
                values[k] = v
    except Exception as exc:
        logger.info("vault fill skipped: %s", exc)


def _render_env(manifest: DeploymentManifest, setup: Optional[DeploymentSetup], sql: Optional[DeploymentSqlSetup],
                passwords: Dict[str, str], template: bool) -> str:
    from app.config import settings

    defaults = {
        "GOOGLE_CLOUD_PROJECT": "", "TEMPORAL_ADDRESS": settings.TEMPORAL_ADDRESS, "TEMPORAL_NAMESPACE": settings.TEMPORAL_NAMESPACE,
        "TEMPORAL_TLS_CERT": "", "TEMPORAL_TLS_KEY": "", "TEMPORAL_TLS_CA": "", "DEPLOYMENT_NAME": f"{manifest.workflow_name}-worker",
        "WORKFLOW_WORKER_ENABLED": "true", "DATABASE_URL": "sqlite:///./sql_app.db",
    }
    secret_keys = {f.key for f in manifest.setup if f.secret}
    groups: Dict[str, List[Tuple[str, str]]] = {"worker": [], "tool": [], "connector": [], "database": [], "other": []}
    worker_keys = ["GOOGLE_SA_JSON_B64", "GOOGLE_CLOUD_PROJECT", "TEMPORAL_ADDRESS", "TEMPORAL_NAMESPACE", "TEMPORAL_TLS_CERT",
                   "TEMPORAL_TLS_KEY", "TEMPORAL_TLS_CA", "DEPLOYMENT_NAME", "WORKFLOW_WORKER_ENABLED", "DATABASE_URL"]
    values: Dict[str, str] = {}
    for k in worker_keys:
        values[k] = _env_value(k, setup, passwords, defaults)
    for f in manifest.setup:
        if f.key not in values:
            values[f.key] = _env_value(f.key, setup, passwords, {f.key: f.default or ""})
    if manifest.uses_knowledge_graph:
        values.setdefault("NEO4J_PASSWORD", passwords.get("NEO4J_PASSWORD", ""))
        values["NEO4J_PASSWORD"] = values["NEO4J_PASSWORD"] or passwords.get("NEO4J_PASSWORD", "")
    if sql is not None:
        if sql.mode == "container":
            values["SQL_DB_PASSWORD"] = passwords.get("SQL_DB_PASSWORD", "")
        else:
            values["SQL_TOOLS_DATABASE_URL"] = sql.url or ""
    if setup and setup.use_vault and not template:
        _vault_fill(manifest, values)
    by_group = {f.key: f.group for f in manifest.setup}
    for k, v in values.items():
        g = "worker" if k in worker_keys or k in ("NEO4J_PASSWORD", "SQL_DB_PASSWORD", "SQL_TOOLS_DATABASE_URL") else by_group.get(k, "other")
        if template and k in secret_keys and k not in passwords:
            v = ""
        groups.setdefault(g, []).append((k, v))
    titles = {
        "worker": "Worker (Google Cloud credentials, Temporal, task queue)",
        "tool": "Tool secrets",
        "connector": "Connectors (tokens or OAuth client credentials)",
        "database": "Databases (connection URLs of your own databases, and the packaged ones)",
        "other": "Other",
    }
    lines = [f"# Environment for the packaged workflow '{manifest.workflow_name}'", ""]
    for g in ("worker", "tool", "connector", "database", "other"):
        if not groups.get(g):
            continue
        lines.append(f"# --- {titles[g]}")
        for k, v in groups[g]:
            lines.append(f"{k}={v}")
        lines.append("")
    return "\n".join(lines)


def _render_compose(manifest: DeploymentManifest, sql: Optional[DeploymentSqlSetup]) -> str:
    env_lines = ["      WORKFLOWS_DIR: /generated_workflows"]
    depends: List[str] = []
    services: List[str] = []
    volumes: List[str] = []
    if manifest.uses_knowledge_graph:
        env_lines.append("      NEO4J_URI: bolt://neo4j:7687")
        depends.append("neo4j")
        services += [
            "  neo4j:",
            "    image: neo4j:5-community",
            "    restart: unless-stopped",
            "    environment:",
            "      NEO4J_AUTH: neo4j/${NEO4J_PASSWORD}",
            "      NEO4J_server_memory_heap_max__size: 512M",
            "      NEO4J_server_memory_pagecache_size: 256M",
            "    volumes:",
            "      - neo4j-data:/data",
            "    healthcheck:",
            '      test: ["CMD-SHELL", "wget -qO- http://localhost:7474 || exit 1"]',
            "      interval: 10s",
            "      timeout: 5s",
            "      retries: 12",
        ]
        volumes.append("  neo4j-data:")
    if sql is not None and sql.mode == "container":
        env_lines.append("      SQL_TOOLS_DATABASE_URL: postgresql+psycopg2://app:${SQL_DB_PASSWORD}@sqldb:5432/app")
        depends.append("sqldb")
        services += [
            "  sqldb:",
            "    image: postgres:16-alpine",
            "    restart: unless-stopped",
            "    environment:",
            "      POSTGRES_USER: app",
            "      POSTGRES_DB: app",
            "      POSTGRES_PASSWORD: ${SQL_DB_PASSWORD}",
            "    volumes:",
            "      - sql-data:/var/lib/postgresql/data",
            "      - ./db/seed.sql:/docker-entrypoint-initdb.d/seed.sql:ro",
            "    healthcheck:",
            '      test: ["CMD-SHELL", "pg_isready -U app -d app"]',
            "      interval: 10s",
            "      timeout: 5s",
            "      retries: 12",
        ]
        volumes.append("  sql-data:")
    out = [
        "services:",
        "  backend:",
        "    build: ./backend",
        "    restart: unless-stopped",
        "    env_file: .env",
        "    environment:",
        *env_lines,
        "    volumes:",
        "      - ./generated_workflows:/generated_workflows",
    ]
    if depends:
        out.append("    depends_on:")
        for d in depends:
            out += [f"      {d}:", "        condition: service_healthy"]
    out += services
    if volumes:
        out += ["", "volumes:", *volumes]
    return "\n".join(out) + "\n"


def _render_readme(manifest: DeploymentManifest, sql: Optional[DeploymentSqlSetup], docker_needed: bool) -> str:
    L = [
        f"# {manifest.workflow_name} — deployment package",
        "",
        manifest.description or "",
        "",
        "This package runs the workflow's Temporal worker. It connects to the platform's Temporal",
        "server (TEMPORAL_ADDRESS, mTLS) and runs every step locally: agents on Gemini with the",
        "service-account key in GOOGLE_SA_JSON_B64, tools from the bundled code.",
        "",
        "## Contents",
        "- `backend/` — the backend source, bundled tool code (`app/bundled_tools/`), `bootstrap_deploy.py` and its manifest",
        f"- `generated_workflows/workflow_{manifest.workflow_name}.py` — the compiled workflow",
        "- `docker-compose.deploy.yml`, `run.sh`, `.env.template`",
        "",
        "## Run",
        "1. Copy `.env.template` to `.env` (if there is no `.env`) and fill in every value, including GOOGLE_SA_JSON_B64",
        "   (`base64 -w0 key.json`), TEMPORAL_ADDRESS and the worker certificate (TEMPORAL_TLS_CERT / TEMPORAL_TLS_KEY).",
        "2. `docker compose -f docker-compose.deploy.yml up -d --build`" + ("" if docker_needed else " — or, without Docker, `sh run.sh`."),
        "3. Watch the log for `Bootstrap complete.` and `Starting Temporal worker task_queue=...`.",
        "",
    ]
    if manifest.agents:
        L += ["## Agents", *[f"- **{a.name}** ({a.model or 'default model'}) — created on first start, reused by name afterwards" for a in manifest.agents], ""]
    if manifest.dynamic_tools:
        L += ["## Bundled tools", *[f"- `{t.name}` v{t.version or '?'}" for t in manifest.dynamic_tools], ""]
    if manifest.connectors:
        L += ["## Connectors (checklist — credentials are never exported)"]
        for c in manifest.connectors:
            how = {"oauth2": "OAuth: bootstrap prints an authorization link to open once", "bearer": f"token in `{', '.join(c.env_keys)}`", "none": "no credentials"}[c.auth]
            L.append(f"- **{c.connector_name}** ({c.server or 'directory connector'}) — {how}; used by {', '.join(c.used_by)}")
        L.append("")
    if manifest.databases:
        L.append("## Databases")
        for d in manifest.databases:
            access = "read-write" if d.access == "read_write" else "read-only"
            qs = ", ".join(q.get("name", "") for q in d.queries) or "none"
            L.append(f"- **Database** `{d.name}` — {d.engine_label or d.engine} {d.database} ({access}); URL in `{d.secret_name}`; used by {', '.join(d.used_by)}; query activities: {qs}")
        L += ["", "Put each URL in `.env` and open the worker's network path to those hosts. Bootstrap checks every",
              "connection on start; the SQL is in `backend/seed/databases.json`.", ""]
    if manifest.uses_knowledge_graph:
        L += ["The knowledge graph runs in the `neo4j` container; its password is set on the first start only.", ""]
    if sql is not None:
        L += [f"SQL tools use {'the packaged PostgreSQL container' if sql.mode == 'container' else 'your database at SQL_TOOLS_DATABASE_URL'}.", ""]
    return "\n".join(L)


_DOCKER_ONLY_RUN = """#!/usr/bin/env sh
echo "This package needs Docker (it runs a database container)."
echo "Run: docker compose -f docker-compose.deploy.yml up -d --build"
exit 1
"""


def _zip_write(zf: zipfile.ZipFile, name: str, data: Any, mode: Optional[int] = None) -> None:
    info = zipfile.ZipInfo(name.replace("\\", "/"), date_time=datetime.now().timetuple()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED
    if mode is not None:
        info.external_attr = (mode & 0xFFFF) << 16
    zf.writestr(info, data if isinstance(data, (bytes, str)) else json.dumps(data, indent=2, default=str))


def build_package_zip(workflow: WorkflowDefinition, manifest: DeploymentManifest, setup: Optional[DeploymentSetup] = None) -> bytes:
    from app.services.temporal_workflows_compiler import compile_workflow_to_python

    sql = _sql_setup(manifest, setup)
    knowledge: Dict[str, Any] = {}
    rules: Dict[str, Any] = {}
    try:
        from app.services import deploy_knowledge

        source_ids = [a.source_agent_id for a in manifest.agents if a.source_agent_id]
        knowledge = deploy_knowledge.export_knowledge(manifest.graph_library_ids) if manifest.uses_knowledge_graph else {}
        rules = deploy_knowledge.export_rules(source_ids) if hasattr(deploy_knowledge, "export_rules") else {}
    except ImportError:
        pass
    except Exception as exc:
        if type(exc).__name__ == "KnowledgeExportError":
            raise PackagingError(str(exc)) from exc
        raise
    code = compile_workflow_to_python(_name_based_definition(workflow, manifest))
    manifest_json = json.loads(manifest.model_dump_json(by_alias=True))
    for t in manifest_json.get("dynamic_tools", []):
        t.pop("source_code", None)

    reqs: Set[str] = set()
    for t in manifest.dynamic_tools:
        reqs.update(t.requirements)
    if sql is not None:
        reqs.add("pymysql" if (sql.url or "").startswith(("mysql", "mariadb")) else "psycopg2-binary")
    for d in manifest.databases:
        if d.pip:
            reqs.add(d.pip)
    db_seed = None
    if manifest.databases:
        try:
            from app.db_connections import portable  # type: ignore

            names = [d.name for d in manifest.databases]
            queries = [q["name"] for d in manifest.databases for q in d.queries]
            db_seed = portable.export(names, queries)
        except LookupError as exc:
            raise PackagingError(f"Cannot package this workflow: {exc}") from exc

    docker_needed = manifest.uses_knowledge_graph or (sql is not None and sql.mode == "container")
    passwords: Dict[str, str] = {}
    if manifest.uses_knowledge_graph:
        passwords["NEO4J_PASSWORD"] = (setup.env.get("NEO4J_PASSWORD") if setup else None) or pysecrets.token_urlsafe(18)
    if sql is not None and sql.mode == "container":
        passwords["SQL_DB_PASSWORD"] = pysecrets.token_urlsafe(18)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, arc in _backend_files():
            _zip_write(zf, arc, path.read_bytes())
        registry: Dict[str, Dict[str, Any]] = {}
        for t in manifest.dynamic_tools:
            vno = t.version_no or t.version or 1
            fname = f"{t.name}_v{vno}.py"
            _zip_write(zf, f"backend/app/bundled_tools/{fname}", t.source_code)
            entry = registry.setdefault(t.name, {"default_version": str(vno), "purpose": t.purpose, "versions": {}})
            entry["versions"][str(vno)] = {"file": fname, "schema": t.tool_schema, "version": t.version,
                                           "output_schema": t.output_schema, "secrets": t.secrets,
                                           "purpose": t.purpose}
        _zip_write(zf, "backend/app/bundled_tools/__init__.py", "")
        _zip_write(zf, "backend/app/bundled_tools/registry.json", {"tools": registry})
        _zip_write(zf, "backend/seed/knowledge.json", knowledge or {})
        _zip_write(zf, "backend/seed/rules.json", rules or {})
        if db_seed is not None:
            _zip_write(zf, "backend/seed/databases.json", db_seed)
        _zip_write(zf, "backend/requirements-tools.txt", "\n".join(sorted(reqs)) + ("\n" if reqs else ""))
        _zip_write(zf, "backend/bootstrap_deploy.py", (_TEMPLATES / "bootstrap_deploy.py").read_bytes())
        _zip_write(zf, "backend/Dockerfile", (_TEMPLATES / "Dockerfile").read_bytes())
        _zip_write(zf, "backend/deploy_manifest.json", manifest_json)
        _zip_write(zf, f"generated_workflows/workflow_{workflow.name}.py", code)
        if sql is not None and sql.mode == "container":
            _zip_write(zf, "db/seed.sql", sql.seed_sql or "-- seed data for the SQL tools\n")
        _zip_write(zf, "docker-compose.deploy.yml", _render_compose(manifest, sql))
        run_sh = _DOCKER_ONLY_RUN if docker_needed else (_TEMPLATES / "run.sh").read_text(encoding="utf-8")
        _zip_write(zf, "run.sh", run_sh.replace("\r\n", "\n"), mode=0o100755)
        _zip_write(zf, ".env.template", _render_env(manifest, setup, sql, passwords, template=True))
        if setup is not None and setup.env:
            _zip_write(zf, ".env", _render_env(manifest, setup, sql, passwords, template=False))
        _zip_write(zf, "manifest.json", manifest_json)
        _zip_write(zf, "README.md", _render_readme(manifest, sql, docker_needed))
    return buf.getvalue()


def encode_service_account(key_json: str) -> str:
    """base64 of a service-account key, for ``GOOGLE_SA_JSON_B64`` (only when the user opts in)."""
    return base64.b64encode(key_json.encode("utf-8")).decode("ascii")
