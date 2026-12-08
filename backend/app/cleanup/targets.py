"""The areas Settings → Cleanup can delete. Each is a ``Target`` with a count (the
preview) and a purge; they run in reference order, and every run ends by re-preparing
the database so the built-in seeds return.

Platform-wide by design: it bypasses workspace scoping (raw SQL) and uses the platform
Google credentials, which is why it is reserved for platform admins. Registry workflows
are archived rather than deleted, and each name is recorded as deleted locally so the
list does not bring it back. The platform's own agents and the native tools survive, as
on a fresh install. A missing remote resource counts as deleted.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
UPLOADS_DIR = BACKEND_DIR / "uploads"
ARCHIVED_WORKFLOWS_DIR = BACKEND_DIR / "_archived_workflows"
_TIMEOUT = 30.0
_CONCURRENCY = 4


@dataclass(frozen=True)
class Target:
    id: str
    title: str
    description: str
    group: str
    remote: bool
    count: Callable[[], Awaitable[int]]
    purge: Callable[[], Awaitable[Dict[str, Any]]]


# --------------------------------------------------------------------------- helpers
def _engine() -> Any:
    from app.database import engine

    if engine is None:
        raise RuntimeError("The database is not available.")
    return engine


def _existing(tables: Iterable[str]) -> List[str]:
    from sqlalchemy import inspect

    names = set(inspect(_engine()).get_table_names())
    return [t for t in tables if t in names]


def _count_rows(table: str, where: str = "", **params: Any) -> int:
    from sqlalchemy import text

    if not _existing([table]):
        return 0
    with _engine().connect() as conn:
        return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}" + (f" WHERE {where}" if where else "")),
                                params).scalar() or 0)


def _clear_tables(*tables: str) -> int:
    from sqlalchemy import text

    removed = 0
    present = set(_existing(tables))
    with _engine().begin() as conn:
        for t in tables:
            if t in present:
                removed += conn.execute(text(f"DELETE FROM {t}")).rowcount or 0
    return removed


def _forget_annotations(*subject_types: str, keep: Optional[Iterable[str]] = None) -> int:
    from sqlalchemy import bindparam, text

    if not subject_types or not _existing(["ontology_annotations"]):
        return 0
    keep = list(keep or [])
    sql = "DELETE FROM ontology_annotations WHERE subject_type IN :types"
    params: Dict[str, Any] = {"types": list(subject_types)}
    stmt = text(sql + (" AND subject_id NOT IN :keep" if keep else "")).bindparams(bindparam("types", expanding=True))
    if keep:
        stmt = stmt.bindparams(bindparam("keep", expanding=True))
        params["keep"] = keep
    with _engine().begin() as conn:
        return conn.execute(stmt, params).rowcount or 0


def _files(directory: Path, pattern: str = "*") -> List[Path]:
    return [p for p in directory.glob(pattern)] if directory.is_dir() else []


def _remove(paths: Iterable[Path]) -> int:
    n = 0
    for p in paths:
        try:
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            n += 1
        except FileNotFoundError:
            pass
    return n


def _ctx(workspace_id: Optional[str] = None) -> Any:
    from app.providers.context import platform_context

    return platform_context(workspace_id)


def _paged(path: str) -> List[Dict[str, Any]]:
    """Reads up to 50 pages of 100 from the Tool Service."""
    import httpx

    out: List[Dict[str, Any]] = []
    base = settings.TOOL_SERVICE_URL.rstrip("/")
    for page in range(50):
        resp = httpx.get(f"{base}{path}", params={"page": page, "page_size": 100}, timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        items = data if isinstance(data, list) else (data.get("items") or data.get("data") or [])
        out.extend(items)
        if len(items) < 100 or isinstance(data, list):
            break
    return out


def _is_missing(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return status == 404 or "not found" in str(exc).lower()


async def _delete_each(ids: Iterable[Any], delete: Callable[[Any], Awaitable[Any]]) -> Dict[str, Any]:
    sem = asyncio.Semaphore(_CONCURRENCY)
    result: Dict[str, Any] = {"deleted": 0, "failed": 0, "errors": []}

    async def one(item: Any) -> None:
        async with sem:
            try:
                await delete(item)
                result["deleted"] += 1
            except Exception as exc:  # noqa: BLE001
                if _is_missing(exc):
                    result["deleted"] += 1
                    return
                result["failed"] += 1
                if len(result["errors"]) < 5:
                    result["errors"].append(f"{item}: {exc}"[:300])

    await asyncio.gather(*(one(i) for i in ids))
    return result


def _forget_executions() -> None:
    try:
        from app.services.workflow_engine import engine, execution_logs

        engine._execution_store.clear()
        engine._stop_requests.clear()
        with execution_logs._buffers_lock:
            execution_logs._buffers.clear()
    except Exception as exc:  # noqa: BLE001
        logger.debug("in-memory executions not cleared: %s", exc)


def _rows(sql: str, **params: Any) -> List[Any]:
    from sqlalchemy import text

    with _engine().connect() as conn:
        return list(conn.execute(text(sql), params).fetchall())


def _invalidate_rules() -> None:
    try:
        from app.rules import store

        store._invalidate()
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- conversations
async def _count_conversations() -> int:
    return await asyncio.to_thread(_count_rows, "provider_conversations")


async def _purge_conversations() -> Dict[str, Any]:
    n = await asyncio.to_thread(_count_rows, "provider_conversations")
    await asyncio.to_thread(_clear_tables, "provider_conversation_entries", "provider_conversations")
    return {"removed": n}


# --------------------------------------------------------------------------- agents
def _agent_rows() -> List[Any]:
    if not _existing(["provider_agents"]):
        return []
    return _rows("SELECT id, metadata FROM provider_agents")


def _unprotected_agent_ids() -> List[str]:
    import json

    from app.rag import optimizer

    out = []
    for agent_id, meta in _agent_rows():
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = {}
        if not optimizer.is_protected(agent_id, meta if isinstance(meta, dict) else {}):
            out.append(agent_id)
    return out


async def _count_agents() -> int:
    return len(await asyncio.to_thread(_unprotected_agent_ids))


def _hard_delete_agents(ids: List[str]) -> int:
    from sqlalchemy import bindparam, text

    if not ids:
        return 0
    with _engine().begin() as conn:
        for table, col in (("provider_agent_versions", "agent_id"), ("rule_assignments", "agent_id"),
                           ("provider_agents", "id")):
            if _existing([table]):
                try:
                    conn.execute(text(f"DELETE FROM {table} WHERE {col} IN :ids")
                                 .bindparams(bindparam("ids", expanding=True)), {"ids": ids})
                except Exception as exc:  # noqa: BLE001 - a table without that column
                    logger.debug("cleanup %s skipped: %s", table, exc)
    return len(ids)


async def _purge_agents() -> Dict[str, Any]:
    ids = await asyncio.to_thread(_unprotected_agent_ids)
    removed = await asyncio.to_thread(_hard_delete_agents, ids)
    keep = [i for i, _ in await asyncio.to_thread(_agent_rows)]
    await asyncio.to_thread(_forget_annotations, "agent", keep=keep)
    _invalidate_rules()
    try:
        from app.services.workflow_engine import agent_call

        for i in ids:
            agent_call.forget(i)
    except Exception:  # noqa: BLE001
        pass
    return {"removed": removed}


# --------------------------------------------------------------------------- workflows
def _remote_workflows() -> List[Dict[str, Any]]:
    """Every page of the workflow registry, across every workspace."""
    from app.auth.context import unscoped
    from app.providers.temporal import registry

    out: List[Dict[str, Any]] = []
    cursor = None
    with unscoped():
        for _ in range(50):
            page = registry.list(None, cursor=cursor, limit=100, include_archived=False)
            out.extend(page.get("items") or [])
            cursor = page.get("next_cursor")
            if not cursor:
                break
    return out


def _local_workflow_names() -> List[str]:
    if not _existing(["workflow_definitions"]):
        return []
    return [r[0] for r in _rows("SELECT name FROM workflow_definitions")]


async def _count_workflows() -> int:
    remote = await asyncio.to_thread(_remote_workflows)
    names = {w.get("name") for w in remote} | set(await asyncio.to_thread(_local_workflow_names))
    return len({n for n in names if n})


def _record_deleted(names: Iterable[str]) -> None:
    from sqlalchemy import text

    if not _existing(["deleted_workflows"]):
        return
    with _engine().begin() as conn:
        for name in {n for n in names if n}:
            exists = conn.execute(text("SELECT 1 FROM deleted_workflows WHERE name = :n"), {"n": name}).first()
            if not exists:
                conn.execute(text("INSERT INTO deleted_workflows (name, deleted_at) VALUES (:n, CURRENT_TIMESTAMP)"),
                             {"n": name})


async def _purge_workflows() -> Dict[str, Any]:
    from app.providers.temporal import registry

    remote = await asyncio.to_thread(_remote_workflows)
    archived = await _delete_each([w["workflow_id"] for w in remote if w.get("workflow_id")],
                                  lambda wid: asyncio.to_thread(registry.archive, wid))
    names = [w.get("name") for w in remote] + await asyncio.to_thread(_local_workflow_names)
    await asyncio.to_thread(_record_deleted, names)
    input_libs = []
    if await asyncio.to_thread(_existing, ["workflow_input_libraries"]):
        input_libs = [r[0] for r in await asyncio.to_thread(_rows, "SELECT DISTINCT library_id FROM "
                                                                   "workflow_input_libraries")]
    libs = await _delete_each(input_libs, _delete_library)
    await asyncio.to_thread(_clear_tables, "workflow_versions", "workflow_revisions", "workflow_input_documents",
                            "workflow_input_libraries", "workflow_definitions", "human_reviews", "local_executions")
    out_dir = Path(settings.GENERATED_WORKFLOWS_DIR)
    if not out_dir.is_absolute():
        out_dir = (BACKEND_DIR / out_dir).resolve()
    files = _remove(_files(out_dir, "workflow_*.py") + _files(out_dir, "__pycache__")
                    + _files(ARCHIVED_WORKFLOWS_DIR))
    _forget_executions()
    await asyncio.to_thread(_forget_annotations, "workflow")
    return {"removed": len({n for n in names if n}), "files": files, "archived": archived, "input_libraries": libs,
            "errors": archived["errors"] + libs["errors"]}


# --------------------------------------------------------------------------- tools
async def _count_tools() -> int:
    import httpx

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.get(f"{settings.TOOL_SERVICE_URL.rstrip('/')}/admin/cleanup")
        resp.raise_for_status()
        data = resp.json()
    return int(data.get("count") or data.get("tools") or 0) if isinstance(data, dict) else 0


async def _purge_tools() -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(f"{settings.TOOL_SERVICE_URL.rstrip('/')}/admin/cleanup")
        resp.raise_for_status()
        data = resp.json() if resp.content else {}
    await asyncio.to_thread(_forget_annotations, "tool", "activity")
    try:
        from app.services import tool_registry

        await tool_registry.refresh_dynamic_tools()
    except Exception as exc:  # noqa: BLE001
        logger.debug("tool registry refresh after cleanup failed: %s", exc)
    return {"removed": int((data or {}).get("tools") or (data or {}).get("removed") or 0), "tool_service": data}


# --------------------------------------------------------------------------- connectors
async def _count_connectors() -> int:
    return await asyncio.to_thread(_count_rows, "provider_connectors", "is_directory = :d OR is_directory IS NULL",
                                   d=False)


def _purge_connector_rows() -> int:
    from sqlalchemy import text

    if not _existing(["provider_connectors"]):
        return 0
    ids = [r[0] for r in _rows("SELECT id FROM provider_connectors WHERE is_directory = :d OR is_directory IS NULL",
                               d=False)]
    if not ids:
        return 0
    from sqlalchemy import bindparam

    with _engine().begin() as conn:
        for table, col in (("provider_connector_credentials", "connector_id"),
                           ("provider_connector_activations", "connector_id"), ("provider_connectors", "id")):
            if _existing([table]):
                try:
                    conn.execute(text(f"DELETE FROM {table} WHERE {col} IN :ids")
                                 .bindparams(bindparam("ids", expanding=True)), {"ids": ids})
                except Exception as exc:  # noqa: BLE001
                    logger.debug("cleanup %s skipped: %s", table, exc)
    return len(ids)


async def _purge_connectors() -> Dict[str, Any]:
    n = await asyncio.to_thread(_purge_connector_rows)
    await asyncio.to_thread(_forget_annotations, "connector")
    return {"removed": n}


# --------------------------------------------------------------------------- libraries
def _library_rows() -> List[Any]:
    if not _existing(["provider_libraries"]):
        return []
    return _rows("SELECT id, workspace_id FROM provider_libraries")


async def _delete_library(library_id: str) -> None:
    from app.providers.google import rag_engine

    ws = next((w for i, w in await asyncio.to_thread(_library_rows) if i == library_id), None)
    await rag_engine.delete_library(_ctx(ws), library_id)


async def _count_libraries() -> int:
    return len(await asyncio.to_thread(_library_rows))


async def _purge_libraries() -> Dict[str, Any]:
    rows = await asyncio.to_thread(_library_rows)
    res = await _delete_each([r[0] for r in rows], _delete_library)
    await asyncio.to_thread(_clear_tables, "rag_extraction_drafts", "rag_documents", "rag_library_ontology",
                            "rag_extraction_rules")
    try:
        from app.rag import graph_store

        if graph_store.available():
            await asyncio.to_thread(graph_store._write, "MATCH (n) WHERE n:Document OR n:Entity OR n:Library "
                                                        "DETACH DELETE n")
    except Exception as exc:  # noqa: BLE001
        res["errors"].append(f"graph: {exc}"[:300])
    await asyncio.to_thread(_forget_annotations, "library")
    return {"removed": res["deleted"], "errors": res["errors"], "failed": res["failed"]}


# --------------------------------------------------------------------------- seeded areas
async def _purge_processes() -> Dict[str, Any]:
    from app.process import templates

    n = await asyncio.to_thread(_count_rows, "process_templates")
    await asyncio.to_thread(_clear_tables, "process_usage", "process_documents", "process_templates")
    await asyncio.to_thread(templates.ensure_builtin)
    return {"removed": n}


async def _purge_rules() -> Dict[str, Any]:
    from app.rules import seed as rules_seed

    n = await asyncio.to_thread(_count_rows, "rules")
    await asyncio.to_thread(_clear_tables, "rule_assignments", "rule_events", "rules", "rule_categories")
    _invalidate_rules()
    await asyncio.to_thread(rules_seed.load_seed)
    _invalidate_rules()
    return {"removed": n}


async def _purge_safety() -> Dict[str, Any]:
    from app.safety import store as safety_store

    n = await asyncio.to_thread(_count_rows, "tool_safety_rules")
    await asyncio.to_thread(_clear_tables, "tool_safety_rules")
    await asyncio.to_thread(safety_store.seed)
    return {"removed": n}


async def _purge_vault() -> Dict[str, Any]:
    n = await asyncio.to_thread(_count_rows, "vault_secrets")
    await asyncio.to_thread(_clear_tables, "vault_audit", "vault_secret_versions", "vault_secrets")
    return {"removed": n}


async def _purge_remote_servers() -> Dict[str, Any]:
    n = await asyncio.to_thread(_count_rows, "remote_servers")
    await asyncio.to_thread(_clear_tables, "remote_deployments", "remote_provider_accounts", "remote_servers")
    return {"removed": n}


async def _count_history() -> int:
    return await asyncio.to_thread(lambda: _count_rows("pipeline_runs") + _count_rows("rule_events"))


async def _purge_history() -> Dict[str, Any]:
    n = await _count_history()
    await asyncio.to_thread(_clear_tables, "pipeline_run_events", "pipeline_runs", "rule_events", "rag_events",
                            "local_executions")
    _forget_executions()
    return {"removed": n}


async def _count_uploads() -> int:
    return len([p for p in _files(UPLOADS_DIR) if p.is_file()])


async def _purge_uploads() -> Dict[str, Any]:
    return {"removed": _remove(p for p in _files(UPLOADS_DIR) if p.is_file())}


async def _count_settings() -> int:
    from app.app_settings.store import get_store

    store = get_store()
    overrides = getattr(store, "overrides", None)
    values = overrides() if callable(overrides) else getattr(store, "_values", {}) or {}
    return len(values)


async def _purge_settings() -> Dict[str, Any]:
    from app.app_settings import tool_service
    from app.app_settings.store import get_store

    keys = await asyncio.to_thread(get_store().reset, None, None, True)
    errors = []
    try:
        await tool_service.reset()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"tool service settings: {exc}"[:300])
    return {"removed": len(keys or []), "errors": errors}


async def _purge_ontology() -> Dict[str, Any]:
    from app.catalog.seed_loader import load_seed

    n = await asyncio.to_thread(_count_rows, "ontology_concepts")
    await asyncio.to_thread(_clear_tables, "ontology_annotations", "ontology_concept_links", "industry_knowledge",
                            "ontology_rule_exceptions", "ontology_rules", "ontology_concepts", "ontology_schemes")
    await asyncio.to_thread(load_seed)
    errors = []
    try:
        from app.rag import unified_graph

        await asyncio.to_thread(unified_graph.sync_taxonomy)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"graph taxonomy: {exc}"[:300])
    return {"removed": n, "errors": errors}


def _table_count(table: str) -> Callable[[], Awaitable[int]]:
    async def count() -> int:
        return await asyncio.to_thread(_count_rows, table)

    return count


TARGETS: List[Target] = [
    Target("conversations", "Conversations", "Every chat conversation and its messages.", "activity", False,
           _count_conversations, _purge_conversations),
    Target("agents", "Agents", "Every agent except the platform's own, with their rule assignments.", "build", True,
           _count_agents, _purge_agents),
    Target("workflows", "Workflows", "Saved workflows, their versions, revisions, run inputs and compiled code; "
                                     "registered workflows are archived.", "build", True,
           _count_workflows, _purge_workflows),
    Target("tools", "Tools and activities", "Generated tools and activities on the Tool Service; the native tools "
                                            "stay.", "build", True, _count_tools, _purge_tools),
    Target("connectors", "Connectors", "Connectors added here; directory connectors stay.", "build", False,
           _count_connectors, _purge_connectors),
    Target("libraries", "Document libraries", "Every library (RAG corpus and its files) and its knowledge graph.",
           "knowledge", True, _count_libraries, _purge_libraries),
    Target("processes", "Process knowledge", "Process templates and documents; the built-in template returns.",
           "knowledge", False, _table_count("process_templates"), _purge_processes),
    Target("rules", "Rules", "Rules, categories and assignments; the recommended rules return.", "governance", False,
           _table_count("rules"), _purge_rules),
    Target("safety", "Tool safety", "Tool safety rules; the defaults return.", "governance", False,
           _table_count("tool_safety_rules"), _purge_safety),
    Target("vault", "Vault", "Every stored secret, its versions and the audit log.", "governance", False,
           _table_count("vault_secrets"), _purge_vault),
    Target("remote_servers", "Remote servers", "Deployment targets (records only; the servers are untouched).",
           "deployment", False, _table_count("remote_servers"), _purge_remote_servers),
    Target("history", "History", "Background runs, rule events and graph events, plus execution history.",
           "activity", False, _count_history, _purge_history),
    Target("uploads", "Uploads", "Uploaded files.", "activity", False, _count_uploads, _purge_uploads),
    Target("settings", "Settings", "Every changed setting, here and on the Tool Service.", "platform", False,
           _count_settings, _purge_settings),
    Target("ontology", "Ontology", "The vocabulary, annotations and industry knowledge; the seed returns.",
           "knowledge", False, _table_count("ontology_concepts"), _purge_ontology),
]
_BY_ID = {t.id: t for t in TARGETS}


def busy() -> List[Dict[str, Any]]:
    running: List[Dict[str, Any]] = []
    try:
        from app.runs.manager import manager

        running += [{"kind": "run", "id": r.id, "title": r.title} for r in manager.active()]
    except Exception as exc:  # noqa: BLE001
        logger.debug("active runs unavailable: %s", exc)
    try:
        from app.services.workflow_engine import engine
        from app.services.workflow_engine.models import WorkflowStatus

        for eid, run in list(engine._execution_store.items()):
            if run.status in (WorkflowStatus.PENDING, WorkflowStatus.RUNNING):
                running.append({"kind": "execution", "id": eid, "title": run.workflow_name})
    except Exception as exc:  # noqa: BLE001
        logger.debug("running executions unavailable: %s", exc)
    return running


async def preview() -> Dict[str, Any]:
    async def one(t: Target) -> Dict[str, Any]:
        row: Dict[str, Any] = {"id": t.id, "title": t.title, "description": t.description, "group": t.group,
                               "remote": t.remote, "count": None, "error": None}
        try:
            row["count"] = await asyncio.wait_for(t.count(), _TIMEOUT)
        except asyncio.TimeoutError:
            row["error"] = "Counting took too long."
        except Exception as exc:  # noqa: BLE001
            row["error"] = str(exc)[:300] or type(exc).__name__
        return row

    rows = await asyncio.gather(*(one(t) for t in TARGETS))
    return {"targets": list(rows), "busy": busy()}


async def run(target_ids: Iterable[str]) -> Dict[str, Any]:
    from app import db_setup
    from app.progress import tracker

    wanted = list(dict.fromkeys(target_ids or []))
    unknown = [t for t in wanted if t not in _BY_ID]
    if unknown:
        raise ValueError(f"Unknown cleanup target(s): {', '.join(unknown)}")
    chosen = [t for t in TARGETS if t.id in wanted]
    results: Dict[str, Dict[str, Any]] = {}
    for i, t in enumerate(chosen):
        tracker.report(f"Deleting {t.title.lower()}…", i, len(chosen))
        started = time.monotonic()
        try:
            out = await t.purge()
            errors = list(out.get("errors") or [])
            results[t.id] = {"ok": not errors and not out.get("failed"), "removed": int(out.get("removed") or 0),
                             "errors": errors, "seconds": round(time.monotonic() - started, 2)}
        except Exception as exc:  # noqa: BLE001 - each target fails on its own
            logger.exception("cleanup of %s failed", t.id)
            results[t.id] = {"ok": False, "removed": 0, "errors": [str(exc)[:300] or type(exc).__name__],
                             "seconds": round(time.monotonic() - started, 2)}
    tracker.report("Restoring the built-in seeds…", len(chosen), len(chosen))
    try:
        await asyncio.to_thread(db_setup.prepare_database, seed_rules=True)
    except Exception as exc:  # noqa: BLE001
        logger.exception("re-preparing the database after cleanup failed")
        results.setdefault("_seeds", {"ok": False, "removed": 0, "errors": [str(exc)[:300]], "seconds": 0})
    return {"results": results, "ok": all(r["ok"] for r in results.values())}
