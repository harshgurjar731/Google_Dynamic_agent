"""The Logs page's view of the traces this backend exports to Cloud Trace. Nothing is
stored locally: every read goes to Cloud Trace (offloaded span attributes from Cloud
Logging) through ``providers.google.trace_reader``, filtered to this service and read
with the calling workspace's credentials. Also provides the admin console's
"actions by person" search (``search_actions``), which ``routes/admin.py`` calls.

Cloud Trace v1 filters are prefix/label matches, so what the v1 filter cannot express
(text in the root name, the ``ok`` status, kinds with several prefixes) is applied to
each page after it is read; a page can therefore hold fewer rows than ``page_size``.
Sign-in and admin traces are no longer exported, but older ones may still be in Cloud
Trace, so private traces are always filtered out here."""
import asyncio
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query

from app.config import settings
from app.observability import tracing
from app.observability.http import PRIVATE_PREFIXES
from app.providers import context as pctx
from app.providers.errors import ProviderError
from app.providers.google import trace_reader

router = APIRouter(prefix="/observability", tags=["observability"])

_HTTP_METHODS = ("POST ", "PUT ", "PATCH ", "DELETE ")
KIND_PREFIXES: Dict[str, Tuple[str, ...]] = {
    "workflow": ("workflow ",),
    "run": ("run ",),
    "pipeline": ("pipeline ",),
    "http": _HTTP_METHODS,
    "llm": ("chat ", "embeddings ", "invoke_agent", "create_agent", "text_completion", "ocr"),
}
_OP_KIND = {"execute_tool": "tool", "evaluate": "rule", "chat": "llm", "embeddings": "llm", "invoke_agent": "agent"}
_MAX_SPANS = 2000
_NOT_YET = "Not in Cloud Trace yet — traces arrive a few seconds after the action finishes."


# --------------------------------------------------------------------------- helpers
def _context(ctx: Any = None) -> Any:
    if ctx is not None:
        return ctx
    try:
        return pctx.current_context()
    except Exception as exc:  # noqa: BLE001 - no usable credentials
        raise HTTPException(status_code=502, detail=f"Cloud Trace API: {exc}")


def _upstream_error(exc: Exception) -> HTTPException:
    status = getattr(exc, "status", None)
    if status == 404:
        return HTTPException(status_code=404, detail=_NOT_YET)
    message = getattr(exc, "message", None) or str(exc)
    return HTTPException(status_code=502, detail=f"Cloud Trace API: {message}")


def _quote(value: str) -> str:
    """Escape backslashes and single quotes for a search expression."""
    return (value or "").replace("\\", "\\\\").replace("'", "\\'")


def _console_link(trace_id: str, ctx: Any = None) -> str:
    template = settings.OBSERVABILITY_CONSOLE_URL or ""
    project = getattr(ctx, "project", None) or getattr(settings, "GOOGLE_CLOUD_PROJECT", "") or ""
    if "{trace_id}" in template:
        return template.replace("{trace_id}", trace_id).replace("{project}", project)
    return f"{template}?trace_id={trace_id}" if template else ""


def _parent_id(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return None if not text or set(text) <= {"0"} else text


def _private_name(name: str) -> bool:
    name = name or ""
    path = name.split(" ", 1)[1] if " " in name else name
    return any(path.startswith(p) for p in PRIVATE_PREFIXES)


def _private_span(span: Dict[str, Any]) -> bool:
    attrs = span.get("attributes") or {}
    flag = attrs.get(tracing.PRIVATE_ATTRIBUTE)
    return flag in (True, "true", "True", "1") or _private_name(span.get("name") or "")


def _scrub_attrs(attrs: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in (attrs or {}).items():
        if tracing.is_secret_field(k.rsplit(".", 1)[-1]):
            out[k] = tracing.REDACTED
        elif k == "app.request.body" and isinstance(v, str):
            try:
                out[k] = json.dumps(tracing.scrub(json.loads(v)))
            except ValueError:
                out[k] = v
        else:
            out[k] = v
    return out


def _span_kind(span: Dict[str, Any]) -> str:
    attrs = span.get("attributes") or {}
    if attrs.get("app.kind"):
        return str(attrs["app.kind"])
    op = str(attrs.get("gen_ai.operation.name") or (span.get("name") or "").split(" ", 1)[0])
    return _OP_KIND.get(op, "span")


def _trace_kind(name: str, attrs: Dict[str, Any]) -> str:
    if attrs.get("app.kind"):
        return str(attrs["app.kind"])
    for kind, prefixes in KIND_PREFIXES.items():
        if any((name or "").startswith(p) for p in prefixes):
            return kind
    return "other"


def _trace_row(summary: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    attrs = summary.get("attributes") or {}
    name = summary.get("name") or ""
    return {"trace_id": summary.get("trace_id"), "name": name, "kind": _trace_kind(name, attrs),
            "workflow_name": summary.get("workflow_name"), "user": summary.get("user"),
            "status": summary.get("status"), "error": summary.get("status") == "ERROR",
            "start_time_ns": summary.get("start_time_ns"), "duration_ms": summary.get("duration_ms"),
            "span_count": summary.get("span_count"), "execution_id": attrs.get("app.execution_id"),
            "workspace_id": attrs.get(tracing.WORKSPACE_ATTRIBUTE), "console_url": _console_link(
                str(summary.get("trace_id") or ""), ctx)}


def _span_row(span: Dict[str, Any]) -> Dict[str, Any]:
    return {"span_id": span.get("span_id"), "parent_span_id": _parent_id(span.get("parent_span_id")),
            "name": span.get("name"), "kind": _span_kind(span), "status": span.get("status"),
            "start_time_ns": span.get("start_time_ns"), "end_time_ns": span.get("end_time_ns"),
            "duration_ms": span.get("duration_ms"), "attributes": _scrub_attrs(span.get("attributes") or {}),
            "logs": span.get("logs") or []}


def _rule_row(span: Dict[str, Any], trace_id: Optional[str] = None) -> Dict[str, Any]:
    a = span.get("attributes") or {}

    def pick(key: str) -> Any:
        return a.get(f"app.rule.{key}") if a.get(f"app.rule.{key}") is not None else a.get(f"gen_ai.evaluation.{key}")

    return {"trace_id": trace_id, "span_id": span.get("span_id"), "rule": pick("name"), "verdict": pick("verdict"),
            "reason": pick("reason") or pick("explanation"), "score": pick("score"),
            "workflow_name": a.get("gen_ai.workflow.name"), "start_time_ns": span.get("start_time_ns")}


def _window(hours: int) -> Tuple[float, float]:
    now = time.time()
    return now - hours * 3600, now + 300


async def _list_page(ctx: Any, filters: Dict[str, Any], page_size: int, cursor: Optional[str]) -> Dict[str, Any]:
    try:
        return await trace_reader.list_traces(ctx, filters, page_size=page_size, page_token=cursor)
    except ProviderError as exc:
        raise _upstream_error(exc)


# --------------------------------------------------------------------------- shared with admin.py
async def trace_detail(trace_id: str, hide_private: bool = True, ctx: Any = None) -> Dict[str, Any]:
    ctx = _context(ctx)
    try:
        data = await trace_reader.get_trace(ctx, trace_id)
    except ProviderError as exc:
        raise _upstream_error(exc)
    spans = sorted(data.get("spans") or [], key=lambda s: s.get("start_time_ns") or 0)
    truncated = len(spans) > _MAX_SPANS
    spans = spans[:_MAX_SPANS]
    ids = {s.get("span_id") for s in spans}
    roots = [s for s in spans if not _parent_id(s.get("parent_span_id")) or s.get("parent_span_id") not in ids]
    root = roots[0] if roots else (spans[0] if spans else None)
    if hide_private and root is not None and _private_span(root):
        raise HTTPException(status_code=404, detail="This trace is not available here.")
    rows = [_span_row(s) for s in spans]
    rules = [_rule_row(s, trace_id) for s in spans if _span_kind(s) == "rule"]
    counts = {"pass": 0, "fixed": 0, "warn": 0, "fail": 0}
    for r in rules:
        v = tracing.RULE_VERDICT.get(str(r.get("verdict") or ""), str(r.get("verdict") or ""))
        if v in counts:
            counts[v] += 1
    trace = _trace_row(data.get("trace") or {}, ctx)
    return {"trace": trace, "root": _span_row(root) if root else None, "spans": rows, "rules": rules,
            "rule_counts": counts, "execution_id": trace.get("execution_id"), "truncated": truncated}


async def search_actions(actor_ref: Optional[str] = None, kind: Optional[str] = None, q: Optional[str] = None,
                         hours: int = 168, page_size: int = 50, cursor: Optional[str] = None,
                         ctx: Any = None) -> Dict[str, Any]:
    """Root spans of http, workflow and run actions (optionally one person's), for the admin console."""
    ctx = _context(ctx)
    start, end = _window(max(1, min(int(hours or 168), 2160)))
    filters: Dict[str, Any] = {"start_time": start, "end_time": end,
                               "labels": {"enduser.id": actor_ref} if actor_ref else {}}
    kinds = (kind,) if kind in ("http", "workflow", "run") else ("http", "workflow", "run")
    if len(kinds) == 1 and len(KIND_PREFIXES[kinds[0]]) == 1:
        filters["name_prefix"] = KIND_PREFIXES[kinds[0]][0]
    page = await _list_page(ctx, filters, max(1, min(int(page_size or 50), 100)), cursor)
    items = []
    for t in page.get("items") or []:
        row = _trace_row(t, ctx)
        attrs = t.get("attributes") or {}
        if row["kind"] not in kinds or _private_name(row["name"]):
            continue
        if q and q.lower() not in (row["name"] or "").lower():
            continue
        items.append({**row, "actor_ref": attrs.get("enduser.id"), "http_status": attrs.get("http.status_code"),
                      "http_method": attrs.get("http.method"), "http_route": attrs.get("http.route")})
    nxt = page.get("next_page_token")
    return {"items": items, "cursor": nxt, "has_more": bool(nxt)}


# --------------------------------------------------------------------------- routes
@router.get("/status")
async def status() -> Dict[str, Any]:
    return {"enabled": tracing.enabled(), "reason": tracing.off_reason(),
            "service_name": settings.OBSERVABILITY_SERVICE_NAME,
            "environment": settings.OBSERVABILITY_ENVIRONMENT, "redaction": bool(settings.OBSERVABILITY_REDACT),
            "endpoint": tracing._endpoint(), "console_url": settings.OBSERVABILITY_CONSOLE_URL}


@router.get("/traces")
async def traces(kind: Optional[str] = None, workflow: Optional[str] = None, status: Optional[str] = None,
                 q: Optional[str] = None, execution_id: Optional[str] = None,
                 hours: int = Query(24, ge=1, le=2160), page_size: int = Query(50, ge=1, le=100),
                 cursor: Optional[str] = None) -> Dict[str, Any]:
    ctx = _context()
    if execution_id:
        try:
            detail = await trace_detail(tracing.execution_trace_hex(execution_id), ctx=ctx)
        except HTTPException as exc:
            if exc.status_code == 404:
                return {"items": [], "cursor": None, "has_more": False}
            raise
        return {"items": [detail["trace"]], "cursor": None, "has_more": False}
    start, end = _window(hours)
    filters: Dict[str, Any] = {"start_time": start, "end_time": end}
    prefixes = KIND_PREFIXES.get(kind or "", ())
    if len(prefixes) == 1:
        filters["name_prefix"] = prefixes[0]
    if workflow:
        filters["workflow_name"] = workflow
    if status == "error":
        filters["status"] = "ERROR"
    page = await _list_page(ctx, filters, page_size, cursor)
    items = []
    for t in page.get("items") or []:
        row = _trace_row(t, ctx)
        name = row["name"] or ""
        if _private_name(name):
            continue
        if prefixes and not any(name.startswith(p) for p in prefixes):
            continue
        if status == "ok" and row["error"]:
            continue
        if q and q.lower() not in name.lower():
            continue
        items.append(row)
    nxt = page.get("next_page_token")
    return {"items": items, "cursor": nxt, "has_more": bool(nxt)}


@router.get("/traces/{trace_id}")
async def get_trace(trace_id: str) -> Dict[str, Any]:
    return await trace_detail(trace_id)


@router.get("/executions/{execution_id}")
async def execution_trace(execution_id: str) -> Dict[str, Any]:
    return await trace_detail(tracing.execution_trace_hex(execution_id))


@router.get("/rules")
async def rules(verdict: Optional[str] = None, rule: Optional[str] = None, workflow: Optional[str] = None,
                hours: int = Query(24, ge=1, le=2160), page_size: int = Query(50, ge=1, le=100),
                cursor: Optional[str] = None) -> Dict[str, Any]:
    ctx = _context()
    start, end = _window(hours)
    filters: Dict[str, Any] = {"start_time": start, "end_time": end, "span_prefix": "evaluate"}
    if workflow:
        filters["workflow_name"] = workflow
    page = await _list_page(ctx, filters, min(page_size, 25), cursor)
    sem = asyncio.Semaphore(6)

    async def _rules_of(trace_id: str) -> List[Dict[str, Any]]:
        async with sem:
            try:
                detail = await trace_detail(trace_id, ctx=ctx)
            except HTTPException:
                return []
            return detail["rules"]

    batches = await asyncio.gather(*[_rules_of(t["trace_id"]) for t in page.get("items") or []])
    items = []
    for row in (r for batch in batches for r in batch):
        v = str(row.get("verdict") or "")
        if verdict and verdict not in (v, tracing.RULE_VERDICT.get(v)):
            continue
        if rule and rule.lower() not in str(row.get("rule") or "").lower():
            continue
        items.append(row)
    items.sort(key=lambda r: r.get("start_time_ns") or 0, reverse=True)
    nxt = page.get("next_page_token")
    return {"items": items[:page_size], "cursor": nxt, "has_more": bool(nxt)}


@router.get("/workflows")
async def workflows(hours: int = Query(720, ge=1, le=2160)) -> Dict[str, Any]:
    ctx = _context()
    start, end = _window(hours)
    names: set = set()
    cursor: Optional[str] = None
    for _ in range(5):
        page = await _list_page(ctx, {"start_time": start, "end_time": end, "name_prefix": "workflow "}, 100, cursor)
        names.update(t.get("workflow_name") for t in page.get("items") or [] if t.get("workflow_name"))
        cursor = page.get("next_page_token")
        if not cursor:
            break
    return {"workflows": sorted(names)}
