"""System health with two outputs: ``user_status()``, a plain-language status for signed-in
users, and ``admin_health()``, a per-component and per-workspace report for platform admins.

Each check returns a ``Check`` (state ok | degraded | down | off; severity critical |
major | minor). Severities are chosen so the optional knowledge graph never makes the
platform "degraded". Results are cached — 15 s per audience key, 60 s per Google
credential fingerprint — so the status indicator every user polls stays cheap. Every
check catches its own errors; nothing here raises to a route.
"""
from __future__ import annotations

import asyncio
import os
import platform
import socket
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.config import settings

VERSION = "2.0.0"
STARTED_AT = time.time()

_TTL = 15.0
_PROVIDER_TTL = 60.0
_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_provider_cache: Dict[str, Tuple[float, "Check"]] = {}
_lock: Optional[asyncio.Lock] = None

_HEADLINES = {
    "operational": "All systems operational",
    "degraded": "Some features are affected",
    "outage": "The platform is unavailable",
}
_USER_NAMES = {
    "database": "Platform",
    "ai_provider": "AI models (Google)",
    "tool_service": "Tools",
    "knowledge_graph": "Knowledge graph",
    "worker": "Workflow runs",
}


@dataclass
class Check:
    key: str
    name: str
    state: str
    severity: str
    message: str
    impact: str = ""
    latency_ms: Optional[int] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _clip(text: Any, n: int = 240) -> str:
    s = str(text or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


# --------------------------------------------------------------------------- checks
def _database() -> Check:
    started = time.monotonic()
    try:
        from sqlalchemy import text

        from app.database import engine

        if engine is None:
            raise RuntimeError("the database engine could not be created")
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        details: Dict[str, Any] = {"driver": settings.DATABASE_URL.split(":", 1)[0]}
        if settings.DATABASE_URL.startswith("sqlite"):
            path = settings.DATABASE_URL.split("///", 1)[-1]
            if os.path.isfile(path):
                details["size_mb"] = round(os.path.getsize(path) / 1_048_576, 1)
        return Check("database", "Database", "ok", "critical", "The database is answering.",
                     latency_ms=_ms(started), details=details)
    except Exception as exc:  # noqa: BLE001
        return Check("database", "Database", "down", "critical", f"The database is not answering: {_clip(exc, 200)}",
                     impact="Nothing can be loaded or saved.", latency_ms=_ms(started))


async def _tool_service() -> Check:
    started = time.monotonic()
    try:
        from app.services.tool_resolver import tool_resolver

        ok = await asyncio.wait_for(tool_resolver.health_check(), 6)
    except Exception as exc:  # noqa: BLE001
        ok, err = False, exc
    else:
        err = None
    if ok:
        return Check("tool_service", "Tool Service", "ok", "major", "The Tool Service is answering.",
                     latency_ms=_ms(started), details={"url": settings.TOOL_SERVICE_URL})
    msg = "The Tool Service is not answering." + (f" ({_clip(err, 200)})" if err else "")
    return Check("tool_service", "Tool Service", "down", "major", msg,
                 impact="Dynamic tools fail and new tools cannot be created.", latency_ms=_ms(started),
                 details={"url": settings.TOOL_SERVICE_URL})


def _provider_context(ws: Optional[str]) -> Tuple[Optional[Any], Optional[str]]:
    """(context, cache key) for a workspace, or the platform when ``ws`` is None."""
    from app.providers import context as pctx

    try:
        ctx = pctx.context_for_workspace(ws) if ws else pctx.platform_context()
    except Exception:  # noqa: BLE001 - no key, or an unusable one
        return None, None
    fp = getattr(ctx, "fingerprint", "") or ""
    if not fp and not ws:
        try:
            from app.providers.google import credentials as gcreds

            fp = gcreds.platform_fingerprint()
        except Exception:  # noqa: BLE001
            fp = ""
    return ctx, (fp or "none")[:16]


async def _ai_provider(context: Any, label: str = "AI models (Google)", cache_key: Optional[str] = None) -> Check:
    if context is None:
        return Check("ai_provider", label, "down", "critical", "No Google credentials are set, so no model can run.",
                     impact="Agents, workflows and tool building cannot call a model.")
    key = cache_key or "none"
    hit = _provider_cache.get(key)
    if hit and time.monotonic() - hit[0] < _PROVIDER_TTL:
        return hit[1]
    from app.providers.google import models_catalog

    started = time.monotonic()
    status, err = 200, None
    try:
        await asyncio.wait_for(asyncio.to_thread(models_catalog.ping, context), 6)
    except asyncio.TimeoutError:
        status, err = 0, "timed out after 6 s"
    except Exception as exc:  # noqa: BLE001
        status, err = int(getattr(exc, "status", 0) or getattr(exc, "status_code", 0) or 0), exc
    if status == 200:
        count = 0
        try:
            from app.app_settings import catalog

            count = len(catalog.load().get("models") or [])
        except Exception:  # noqa: BLE001
            pass
        check = Check("ai_provider", label, "ok", "critical", "Google models are answering.",
                      latency_ms=_ms(started), details={"models": count, "project": getattr(context, "project", None)})
    elif status in (401, 403):
        check = Check("ai_provider", label, "down", "critical",
                      f"Google rejected the API key (HTTP {status}).",
                      impact="Agents, workflows and tool building cannot call a model.", latency_ms=_ms(started))
    elif status == 429:
        check = Check("ai_provider", label, "degraded", "critical", "Google is rate limiting requests (HTTP 429).",
                      impact="Model calls may be slow or fail; they are retried.", latency_ms=_ms(started))
    elif status:
        check = Check("ai_provider", label, "degraded", "critical", f"Google answered with HTTP {status}: "
                                                                  f"{_clip(err, 200)}",
                      impact="Some model calls may fail.", latency_ms=_ms(started))
    else:
        check = Check("ai_provider", label, "down", "critical", f"Google could not be reached: {_clip(err, 200)}",
                      impact="Agents, workflows and tool building cannot call a model.", latency_ms=_ms(started))
    _provider_cache[key] = (time.monotonic(), check)
    return check


def _knowledge_graph() -> Check:
    try:
        from app.rag import graph_store

        if graph_store.available():
            return Check("knowledge_graph", "Knowledge graph", "ok", "minor", "The knowledge graph is answering.")
    except Exception as exc:  # noqa: BLE001
        return Check("knowledge_graph", "Knowledge graph", "off", "minor",
                     f"The knowledge graph is not available: {_clip(exc, 200)}",
                     impact="Graph search and graph-backed answers are unavailable.")
    return Check("knowledge_graph", "Knowledge graph", "off", "minor", "The knowledge graph is not connected.",
                 impact="Graph search and graph-backed answers are unavailable.")


async def _temporal() -> Optional[str]:
    try:
        from app.providers.temporal import client as tclient

        await tclient.ping(3.0)
        return None
    except Exception as exc:  # noqa: BLE001
        return _clip(exc or type(exc).__name__, 200)


async def _worker(ws: Optional[str]) -> Optional[Check]:
    from app.auth import workers

    try:
        if not ws or not workers._enabled():
            return None
        view = await asyncio.to_thread(workers.worker_for, ws)
        if not view.get("published_workflows"):
            return None
        temporal_error = await _temporal()
        details = {"deployment": view.get("deployment"), "restarts": view.get("restarts"),
                   "published": len(view["published_workflows"])}
        if temporal_error:
            return Check("worker", "Workflow worker", "down", "major",
                         f"The workflow engine is not answering: {temporal_error}",
                         impact="Published workflows cannot run.", details=details)
        state, stale = view.get("state"), bool(view.get("stale"))
        if state == "running" and not stale:
            return Check("worker", "Workflow worker", "ok", "major", "The workflow worker is running.", details=details)
        if stale:
            msg = "The workflow worker stopped reporting."
        elif state in ("crashed", "restarting", "backoff"):
            msg = "The workflow worker crashed and is restarting."
        else:
            msg = "The workflow worker is not running."
        if view.get("last_error"):
            details["last_error"] = _clip(view["last_error"], 300)
        return Check("worker", "Workflow worker", "down", "major", msg, impact="Published workflows cannot run.",
                     details=details)
    except Exception as exc:  # noqa: BLE001
        return Check("worker", "Workflow worker", "down", "major", f"The worker status could not be read: "
                                                                   f"{_clip(exc, 200)}",
                     impact="Published workflows may not run.")


def _observability() -> Check:
    if not settings.OBSERVABILITY_ENABLED:
        return Check("observability", "Observability", "off", "minor", "Trace export is turned off.",
                     impact="The Logs page shows no new traces.")
    try:
        from app.providers.context import platform_context

        ctx = platform_context()
        return Check("observability", "Observability", "ok", "minor", "Traces are exported to Cloud Trace.",
                     details={"project": getattr(ctx, "project", None),
                              "environment": settings.OBSERVABILITY_ENVIRONMENT})
    except Exception as exc:  # noqa: BLE001
        return Check("observability", "Observability", "degraded", "minor",
                     f"Trace export has no platform credentials: {_clip(exc, 200)}",
                     impact="The Logs page shows no new traces.")


def _vault() -> Check:
    try:
        from sqlalchemy import func

        from app.auth.context import unscoped
        from app.database import SessionLocal
        from app.vault import crypto
        from app.vault.models import VaultSecret

        status = crypto.key_status()
        with unscoped():
            db = SessionLocal()
            try:
                total = db.query(func.count(VaultSecret.id)).scalar() or 0
                old = db.query(func.count(VaultSecret.id)).filter(VaultSecret.key_id != status["primary_key_id"]) \
                    .scalar() or 0
            finally:
                db.close()
        details = {"entries": int(total), "key_source": status.get("source"), "keys": len(status.get("key_ids") or [])}
        if old:
            return Check("vault", "Vault", "degraded", "minor",
                         f"{old} value(s) are still encrypted with an older master key.",
                         impact="Rotate the vault so retired keys can be removed.", details=details)
        return Check("vault", "Vault", "ok", "minor", "The vault is readable.", details=details)
    except Exception as exc:  # noqa: BLE001
        return Check("vault", "Vault", "down", "major", f"The vault could not be read: {_clip(exc, 200)}",
                     impact="Credentials cannot be resolved for tools and connectors.")


def _model_catalog() -> Check:
    try:
        from app.app_settings import catalog

        data = catalog.load()
        details = {"models": len(data.get("models") or []), "fetched_at": data.get("fetched_at"),
                   "source": data.get("source")}
        if data.get("error"):
            return Check("model_catalog", "Model catalog", "degraded", "minor",
                         f"The last catalog refresh failed: {_clip(data['error'], 200)}",
                         impact="Model choices may be out of date.", details=details)
        if catalog.is_stale():
            return Check("model_catalog", "Model catalog", "degraded", "minor", "The model catalog is out of date.",
                         impact="Model choices may be out of date.", details=details)
        return Check("model_catalog", "Model catalog", "ok", "minor", "The model catalog is current.",
                     details=details)
    except Exception as exc:  # noqa: BLE001
        return Check("model_catalog", "Model catalog", "degraded", "minor",
                     f"The model catalog could not be read: {_clip(exc, 200)}")


# --------------------------------------------------------------------------- verdict and cache
def _verdict(checks: List[Check]) -> str:
    if any(c.severity == "critical" and c.state == "down" for c in checks):
        return "outage"
    if any(c.severity in ("critical", "major") and c.state in ("down", "degraded") for c in checks):
        return "degraded"
    return "operational"


async def _cached(key: str, build: Callable[[], Awaitable[Dict[str, Any]]]) -> Dict[str, Any]:
    global _lock
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    if _lock is None:
        _lock = asyncio.Lock()
    async with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < _TTL:
            return hit[1]
        value = await build()
        _cache[key] = (time.monotonic(), value)
        return value


def clear_cache() -> None:
    _cache.clear()
    _provider_cache.clear()


async def _safe(coro: Awaitable[Any], key: str, name: str, severity: str) -> Any:
    try:
        return await coro
    except Exception as exc:  # noqa: BLE001
        return Check(key, name, "down", severity, f"The check failed: {_clip(exc, 200)}")


# --------------------------------------------------------------------------- public
async def user_status(ws: Optional[str]) -> Dict[str, Any]:
    async def build() -> Dict[str, Any]:
        ctx, fp = await asyncio.to_thread(_provider_context, ws)
        results = await asyncio.gather(
            _safe(asyncio.to_thread(_database), "database", "Database", "critical"),
            _safe(_ai_provider(ctx, "AI models (Google)", fp), "ai_provider", "AI models (Google)", "critical"),
            _safe(_tool_service(), "tool_service", "Tool Service", "major"),
            _safe(_worker(ws), "worker", "Workflow worker", "major"),
            _safe(asyncio.to_thread(_knowledge_graph), "knowledge_graph", "Knowledge graph", "minor"))
        checks = [c for c in results if c is not None]
        components = []
        for c in checks:
            row = {"key": c.key, "name": _USER_NAMES.get(c.key, c.name), "state": c.state, "message": c.message}
            if c.state != "ok" and c.impact:
                row["impact"] = c.impact
            components.append(row)
        status = _verdict(checks)
        return {"status": status, "headline": _HEADLINES[status], "components": components,
                "issues": [r for r in components if r["state"] in ("down", "degraded", "off")],
                "checked_at": time.time()}

    return await _cached(f"user:{ws or '-'}", build)


def _api() -> Check:
    return Check("api", "Backend API", "ok", "critical", "The backend is answering.",
                 details={"version": VERSION, "uptime_seconds": int(time.time() - STARTED_AT),
                          "python": platform.python_version(), "host": socket.gethostname()})


def _workspace_rows() -> Tuple[List[Dict[str, Any]], List[Check]]:
    from app.auth import store, workers

    workspaces = store.list_workspaces()
    status = workers.read_status()
    files = workers.files_by_workspace()
    enabled = bool(status.get("enabled", workers._enabled()))
    stale = bool(status.get("stale"))
    rows, invalid, down = [], [], []
    for w in workspaces:
        entry = next((x for x in status.get("workers") or [] if x.get("workspace_id") == w["id"]), None)
        published = [f[len("workflow_"):-3] for f in files.get(w["id"], [])]
        state = (entry or {}).get("state") or ("idle" if enabled else "stopped")
        rows.append({"id": w["id"], "name": w["name"], "disabled": w.get("disabled"),
                     "key_status": w.get("key_status"), "key_error": w.get("key_error"),
                     "worker_state": state, "worker_stale": stale, "published_workflows": len(published),
                     "restarts": (entry or {}).get("restarts", 0),
                     "last_error": _clip((entry or {}).get("last_error"), 300) or None})
        if w.get("disabled"):
            continue
        key_bad = w.get("key_status") == "invalid"
        if key_bad:
            invalid.append(w["name"])
        elif enabled and published and (state != "running" or stale):
            down.append(w["name"])
    checks: List[Check] = []
    if invalid:
        checks.append(Check("workspace_keys", "Workspace keys", "degraded", "major",
                            f"{len(invalid)} workspace(s) have an invalid Google key: {', '.join(invalid)[:200]}",
                            impact="Those workspaces cannot call models or run workflows."))
    if not enabled:
        checks.append(Check("workers", "Workflow workers", "off", "minor", "The workflow worker is turned off.",
                            impact="Published workflows do not run on this server."))
    elif down:
        checks.append(Check("workers", "Workflow workers", "down", "major",
                            f"The worker is not running for {len(down)} workspace(s): {', '.join(down)[:200]}",
                            impact="Their published workflows cannot run."))
    else:
        checks.append(Check("workers", "Workflow workers", "ok", "major", "Every workspace's worker is running."))
    return rows, checks


async def admin_health(refresh: bool = False) -> Dict[str, Any]:
    if refresh:
        clear_cache()

    async def build() -> Dict[str, Any]:
        ctx, fp = await asyncio.to_thread(_provider_context, None)
        temporal_error = await _temporal()
        results = await asyncio.gather(
            _safe(asyncio.to_thread(_database), "database", "Database", "critical"),
            _safe(_ai_provider(ctx, "AI models (platform credentials)", fp), "ai_provider", "AI models", "critical"),
            _safe(_tool_service(), "tool_service", "Tool Service", "major"),
            _safe(asyncio.to_thread(_knowledge_graph), "knowledge_graph", "Knowledge graph", "minor"),
            _safe(asyncio.to_thread(_observability), "observability", "Observability", "minor"),
            _safe(asyncio.to_thread(_vault), "vault", "Vault", "major"),
            _safe(asyncio.to_thread(_model_catalog), "model_catalog", "Model catalog", "minor"))
        checks: List[Check] = [_api()] + [c for c in results if c is not None]
        checks.append(Check("temporal", "Workflow engine (Temporal)", "down" if temporal_error else "ok", "major",
                            f"Temporal is not answering: {temporal_error}" if temporal_error
                            else "Temporal is answering.",
                            impact="Workflows cannot run." if temporal_error else "",
                            details={"address": settings.TEMPORAL_ADDRESS, "namespace": settings.TEMPORAL_NAMESPACE}))
        try:
            rows, ws_checks = await asyncio.to_thread(_workspace_rows)
        except Exception as exc:  # noqa: BLE001
            rows, ws_checks = [], [Check("workers", "Workflow workers", "down", "major",
                                         f"The worker status could not be read: {_clip(exc, 200)}")]
        checks += ws_checks
        status = _verdict(checks)
        return {"status": status, "headline": _HEADLINES[status], "components": [c.as_dict() for c in checks],
                "workspaces": rows, "version": VERSION, "checked_at": time.time()}

    return await _cached("admin", build)
