"""FastAPI entry point of the backend API (port 8000): builds the ``app`` object, wires
middleware, exception handlers and every router, and runs the boot and shutdown
housekeeping in ``lifespan``.

Order matters twice. ``executions.router`` is included before ``workflows.router``, or
``/workflows/executions/...`` would be matched by ``/workflows/{workflow_name}``. CORS is
added last (outermost), so error responses still carry CORS headers, and Auth sits
outside tracing and progress, so spans are tagged with the workspace. The worker is
started with ``subprocess.Popen`` (not asyncio): Uvicorn on Windows uses a
``SelectorEventLoop``, which has no async subprocesses. Many imports sit inside
``lifespan`` because those modules have heavy import-time side effects or would create
import cycles at module level."""
import asyncio
import logging
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import exceptions
from app.auth.middleware import AuthMiddleware
from app.auth.store import AuthError
from app.config import settings
from app.dependencies import WorkspaceKeyMissing
from app.observability.http import ActionTracingMiddleware
from app.progress.middleware import OpProgressMiddleware

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s")
for _noisy in ("temporalio.worker._workflow", "google_genai.models"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
logger = logging.getLogger("app.main")

VERSION = "2.0.0"
BACKEND_DIR = Path(__file__).resolve().parent.parent
UPLOADS_DIR = BACKEND_DIR / "uploads"
_SEARCH_ATTRIBUTE_RETRIES = 20


# --------------------------------------------------------------------------- boot helpers
def _step(label: str):
    """Decorator-free guard: run ``fn`` and log a warning on failure, never raising."""

    class _Guard:
        def __enter__(self) -> None:
            return None

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
            if exc is not None:
                logger.warning("⚠️ %s skipped: %s", label, exc)
            return True

    return _Guard()


async def _ensure_search_attributes_later() -> None:
    from app.providers.temporal.client import ensure_search_attributes

    delay = 2.0
    for _ in range(_SEARCH_ATTRIBUTE_RETRIES):
        try:
            added = await ensure_search_attributes()
            if added:
                logger.info("✅ Temporal search attributes added: %s", ", ".join(map(str, added)))
            return
        except Exception as exc:  # noqa: BLE001 - Temporal may still be starting
            logger.info("ℹ️ Temporal not ready for search attributes (%s); retrying in %.0fs", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)
    logger.warning("⚠️ Temporal search attributes were not ensured; workflow listing filters may be incomplete")


async def _all_agents(client: Any) -> list:
    from app.services import agent_service

    out: list = []
    for page in range(50):
        batch = (await agent_service.list_agents(client, page, 100)).get("items") or []
        out.extend(batch)
        if len(batch) < 100:
            break
    return out


async def _classify_agents(client: Any) -> Dict[str, int]:
    """File foundation agents under the System domain; schedule LLM classification for agents with no domain."""
    from app.catalog import store as cstore
    from app.catalog import tagging
    from app.catalog.vocab import SYSTEM_DOMAIN, AgentTier, coerce_tier
    from app.services import agent_service

    agents = await _all_agents(client)
    ids = [str(a.get("id")) for a in agents if a.get("id")]
    annotated = await asyncio.to_thread(cstore.annotations_for_many, "agent", ids) if ids else {}
    tiers = await asyncio.to_thread(cstore.tiers_for_agents, ids) if ids else {}
    refiled = scheduled = 0
    for a in agents:
        aid = str(a.get("id"))
        tier = coerce_tier(tiers.get(aid) or (a.get("metadata") or {}).get("tier") or "")
        domains = list((annotated.get(aid) or {}).get("serves_domain") or [])
        if tier == AgentTier.FOUNDATION.value and domains != [SYSTEM_DOMAIN]:
            written = await asyncio.to_thread(tagging.annotate_agent, aid, a.get("name") or "",
                                              a.get("description") or "", a.get("instructions") or "",
                                              AgentTier.FOUNDATION.value)
            annotated.setdefault(aid, {})["serves_domain"] = list(written.get("serves_domain") or [SYSTEM_DOMAIN])
            refiled += 1
    for a in agents:
        aid = str(a.get("id"))
        if (annotated.get(aid) or {}).get("serves_domain"):
            continue
        agent_service.schedule_classification(client, "agent", aid, a.get("name") or "", a.get("description") or "",
                                              (a.get("instructions") or "")[:2000])
        scheduled += 1
    return {"refiled": refiled, "scheduled": scheduled}


def _backfill_workflow_annotations() -> int:
    from app.catalog import store as cstore
    from app.catalog import tagging
    from app.services.workflow_engine import engine

    workflows = engine.list_workflows()
    have = cstore.annotations_for_many("workflow", [w.name for w in workflows])
    n = 0
    for wf in workflows:
        if (have.get(wf.name) or {}).get("serves_domain"):
            continue
        step_text = "\n".join(f"{s.id}: {getattr(s, 'description', '') or ''}" for s in wf.steps)[:2000]
        if tagging.annotate_workflow(wf.name, wf.description, step_text):
            n += 1
    return n


def _start_worker() -> Optional[subprocess.Popen]:
    script = BACKEND_DIR / "app" / "services" / "workflow_worker.py"
    try:
        proc = subprocess.Popen([sys.executable, str(script)], cwd=str(BACKEND_DIR), env=os.environ.copy())
        logger.info("✅ Temporal worker supervisor started (pid %s)", proc.pid)
        return proc
    except Exception:  # noqa: BLE001
        logger.warning("⚠️ Temporal worker supervisor could not start", exc_info=True)
        return None


def _stop_worker(proc: Optional[subprocess.Popen]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=8.0)
    except subprocess.TimeoutExpired:
        proc.kill()
    except Exception as exc:  # noqa: BLE001
        logger.warning("worker shutdown: %s", exc)


# --------------------------------------------------------------------------- lifespan
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from app.core.runtime import configure_threads, drain, spawn
    from app.db_setup import prepare_database
    from app.dependencies import init_provider
    from app.observability import tracing
    from app.remote_servers.deployers import recover_interrupted
    from app.services.workflow_engine import execution_logs

    # unguarded core
    configure_threads()
    tracing.setup("api")
    client = init_provider()
    execution_logs.install()
    prepare_database(seed_rules=False)
    recovered = recover_interrupted()
    if recovered:
        logger.info("ℹ️ %d interrupted remote deployment(s) marked failed", recovered)

    with _step("Run recovery"):
        from app.runs import recovery
        from app.runs import store as run_store
        from app.services.workflow_engine import run_history

        logger.info("✅ Runs: %d interrupted, local executions %s, stuck work %s, %d pruned",
                    run_store.mark_interrupted(), run_history.interrupt_orphans(), recovery.close_stuck_work(),
                    run_store.prune())
    with _step("Rules seed"):
        from app.rules import seed as rules_seed
        from app.rules import store as rules_store

        logger.info("✅ Rules: %d recommended added, %d old events pruned", rules_seed.load_seed(),
                    rules_store.prune_events())
    with _step("Neo4j constraints"):
        from app.rag import graph_store, timeline

        if graph_store.ensure_constraints():
            logger.info("✅ Neo4j constraints ready; %d old RAG timelines pruned", timeline.prune())
        else:
            logger.info("ℹ️ Neo4j is not reachable — graph RAG is disabled until `docker compose up -d neo4j`")
    with _step("Ontology seed"):
        from app.catalog.seed_loader import load_seed

        logger.info("✅ Ontology seed: %s", load_seed())
    with _step("Workflow annotations backfill"):
        logger.info("✅ Workflow annotations backfilled: %d", await asyncio.to_thread(_backfill_workflow_annotations))
    with _step("Agent domain classification"):
        logger.info("✅ Agents: %s", await _classify_agents(client))
    with _step("System agents"):
        from app.rag import ontology_agent, optimizer

        await optimizer.ensure_system_agent(client)
        await ontology_agent.ensure_agent(client)
        logger.info("✅ Query optimiser and ontology architect agents ready")
    with _step("Library domain backfill"):
        from app.rag import library_domain

        logger.info("✅ Library domains: %s", await library_domain.backfill(client))
    with _step("Taxonomy mirror"):
        from app.rag import unified_graph

        logger.info("✅ Taxonomy mirrored: %s", await asyncio.to_thread(unified_graph.sync_taxonomy))
    with _step("RAG tool reconcile"):
        from app.rag import rag_tools

        logger.info("✅ Domain-search tool reconciled: %s", await rag_tools.backfill_rag_tool(client))
    with _step("Background provisioning"):
        from app.auth.provision import provision_all
        from app.runs.recovery import reclaim_interrupted_plans

        spawn(provision_all(), name="provision_all")
        spawn(reclaim_interrupted_plans(), name="reclaim_interrupted_plans")
    with _step("Temporal search attributes"):
        spawn(_ensure_search_attributes_later(), name="temporal_search_attributes")
    with _step("Dynamic tools"):
        from app.services import tool_registry

        logger.info("✅ Dynamic tools loaded: %d", await tool_registry.refresh_dynamic_tools())
    catalog_task: Optional[asyncio.Task] = None
    with _step("Model catalog refresh"):
        from app.app_settings.catalog import refresh_loop

        catalog_task = asyncio.create_task(refresh_loop(), name="model_catalog_refresh")
    worker_proc: Optional[subprocess.Popen] = None
    if settings.WORKFLOW_WORKER_ENABLED:
        worker_proc = _start_worker()

    yield

    if catalog_task is not None:
        catalog_task.cancel()
    with _step("Run manager shutdown"):
        from app.runs.manager import manager

        await manager.shutdown()
    with _step("Drain background tasks"):
        from app.services.workflow_engine import engine, run_history

        await drain(timeout=5)
        run_history.interrupt_live(engine.live_runs())
    _stop_worker(worker_proc)
    with _step("Neo4j close"):
        from app.rag import graph_store

        graph_store.close()
    with _step("Observability flush"):
        tracing.flush()
        tracing.shutdown()


# --------------------------------------------------------------------------- app
app = FastAPI(title="Dynamic Agent API", version=VERSION, lifespan=lifespan)

app.add_middleware(ActionTracingMiddleware)
app.add_middleware(OpProgressMiddleware)
try:
    from app.progress.tracker import install_log_forwarding

    install_log_forwarding()
except Exception as _exc:  # noqa: BLE001
    logger.warning("progress log forwarding not installed: %s", _exc)
app.add_middleware(AuthMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins_list, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(AuthError)
async def auth_error_handler(request: Request, exc: AuthError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code})


@app.exception_handler(WorkspaceKeyMissing)
async def workspace_key_handler(request: Request, exc: WorkspaceKeyMissing) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc), "code": "workspace_key"})


app.add_exception_handler(exceptions.ProviderAPIError, exceptions.provider_api_error_handler)
try:
    from app.providers.errors import ProviderError

    app.add_exception_handler(ProviderError, exceptions.provider_error_handler)
except ImportError:
    pass
app.add_exception_handler(exceptions.AgentNotFoundError, exceptions.agent_not_found_handler)
app.add_exception_handler(exceptions.ConversationNotFoundError, exceptions.conversation_not_found_handler)
app.add_exception_handler(exceptions.ToolServiceError, exceptions.tool_service_error_handler)
app.add_exception_handler(exceptions.WorkflowError, exceptions.workflow_error_handler)
app.add_exception_handler(Exception, exceptions.generic_error_handler)

from app.routes import (  # noqa: E402 - after the app and middleware exist
    admin,
    agents,
    auth,
    chat,
    cleanup,
    connectors,
    conversations,
    db_connections,
    industry_knowledge,
    internal,
    knowledge,
    libraries,
    observability,
    ontology,
    orchestrator,
    processes,
    progress,
    rag,
    remote_servers,
    reviews,
    rules,
    runs,
)
from app.routes import safety as safety_routes  # noqa: E402
from app.routes import settings as settings_routes  # noqa: E402
from app.routes import status, tools, uploads, vault  # noqa: E402

API = settings.API_PREFIX or "/api"
for _module in (auth, status, admin, agents, conversations, chat, orchestrator, tools, uploads, libraries,
                remote_servers, connectors, ontology, rag, rules, runs, progress, observability, settings_routes,
                cleanup, processes, knowledge, industry_knowledge, reviews, safety_routes, vault, db_connections,
                internal):
    app.include_router(_module.router, prefix=API)

UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")

for _name in ("executions", "workflows", "workflow_revisions", "workflow_deployment"):  # executions first
    try:
        _mod = __import__(f"app.routes.{_name}", fromlist=["router"])
        app.include_router(_mod.router, prefix=API)
    except ImportError:
        logger.exception("router %s not loaded", _name)


@app.get("/health")
async def health_check() -> Dict[str, Any]:
    from app.services.tool_resolver import tool_resolver

    try:
        reachable = await tool_resolver.health_check()
    except Exception:  # noqa: BLE001
        reachable = False
    return {"status": "healthy", "service": "dynamic-agent", "version": VERSION,
            "docker_tool_service": "reachable" if reachable else "unreachable"}
