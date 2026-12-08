"""Read traces back from Cloud Trace (v1) and offloaded attributes from Cloud Logging,
in the shapes the Logs page and the admin activity view use.

Traces appear 2-10 s after export. A 404 becomes ``NotFound`` (routes say "Not in
Cloud Trace yet ..."). Cloud Trace v1 rewrites some semantic label keys (for example
``/http/method``); ``LABEL_ALIASES`` maps them back to the names the export wrote.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.config import settings
from app.providers.errors import NotFound, from_google_exception

logger = logging.getLogger(__name__)

LABEL_ALIASES = {
    "/http/method": "http.method",
    "/http/status_code": "http.status_code",
    "/http/url": "http.url",
    "/http/route": "http.route",
    "/http/host": "http.host",
    "/http/user_agent": "http.user_agent",
    "/component": "component",
    "/agent": "agent",
    "g.co/agent": "agent",
    "g.co/r/generic_node/location": "location",
    "/stacktrace": "stacktrace",
}
OFFLOAD_PREFIX = "log:"


def normalise_key(key: str) -> str:
    if key in LABEL_ALIASES:
        return LABEL_ALIASES[key]
    return key[1:] if key.startswith("/") and "." in key else key


def _ns(ts: Any) -> int:
    if ts is None:
        return 0
    if isinstance(ts, datetime):
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return int(ts.timestamp() * 1_000_000_000)
    seconds = getattr(ts, "seconds", None)
    if seconds is not None:
        return int(seconds) * 1_000_000_000 + int(getattr(ts, "nanos", 0) or 0)
    return 0


def _status(labels: Dict[str, str]) -> str:
    code = labels.get("otel.status_code") or labels.get("status.code") or labels.get("/status/code")
    if code in ("ERROR", "2") or labels.get("error") in ("true", "True"):
        return "ERROR"
    return "OK"


def map_span(span: Any) -> Dict[str, Any]:
    labels = {normalise_key(k): v for k, v in dict(getattr(span, "labels", {}) or {}).items()}
    start, end = _ns(getattr(span, "start_time", None)), _ns(getattr(span, "end_time", None))
    parent = getattr(span, "parent_span_id", 0) or 0
    return {
        "span_id": format(int(span.span_id), "016x") if str(getattr(span, "span_id", "")).isdigit() else str(span.span_id),
        "parent_span_id": (format(int(parent), "016x") if str(parent).isdigit() else str(parent)) if parent else None,
        "name": span.name,
        "start_time_ns": start,
        "end_time_ns": end,
        "duration_ms": round((end - start) / 1_000_000, 3) if end and start else 0,
        "status": _status(labels),
        "attributes": labels,
        "logs": [],
    }


def summarise(trace_id: str, spans: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not spans:
        return {"trace_id": trace_id, "name": "", "span_count": 0}
    ids = {s["span_id"] for s in spans}
    roots = [s for s in spans if not s["parent_span_id"] or s["parent_span_id"] not in ids]
    root = min(roots or spans, key=lambda s: s["start_time_ns"] or 0)
    attrs = root["attributes"]
    start = min(s["start_time_ns"] for s in spans if s["start_time_ns"]) if any(s["start_time_ns"] for s in spans) else 0
    end = max(s["end_time_ns"] for s in spans)
    return {
        "trace_id": trace_id,
        "name": root["name"],
        "workflow_name": attrs.get("gen_ai.workflow.name") or attrs.get("workflow.name"),
        "user": attrs.get("enduser.id"),
        "service": attrs.get("service.name") or settings.OBSERVABILITY_SERVICE_NAME,
        "status": "ERROR" if any(s["status"] == "ERROR" for s in spans) else "OK",
        "start_time_ns": start,
        "end_time_ns": end,
        "duration_ms": round((end - start) / 1_000_000, 3) if end and start else 0,
        "span_count": len(spans),
        "attributes": attrs,
    }


def build_filter(filters: Optional[Dict[str, Any]]) -> str:
    """Cloud Trace v1 list filter from the Logs page filters."""
    f = dict(filters or {})
    parts: List[str] = []
    service = f.get("service") or settings.OBSERVABILITY_SERVICE_NAME
    if service:
        parts.append(f"+service.name:{service}")
    if f.get("workflow_name"):
        parts.append(f"+/gen_ai.workflow.name:{f['workflow_name']}")
    if f.get("user_id"):
        parts.append(f"+enduser.id:user:{f['user_id']}")
    if f.get("name_prefix"):
        parts.append(f"root:{f['name_prefix']}")
    if f.get("span_prefix"):
        parts.append(f"span:{f['span_prefix']}")
    for key, value in (f.get("labels") or {}).items():
        if key and value not in (None, ""):
            parts.append(f"+{key}:{value}")
    if f.get("status") == "ERROR":
        parts.append("+otel.status_code:ERROR")
    return " ".join(parts)


def _ts(value: Any) -> Any:
    from google.protobuf import timestamp_pb2

    if value is None:
        return None
    if isinstance(value, (int, float)):
        value = datetime.fromtimestamp(value / (1e9 if value > 1e12 else 1), tz=timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    ts = timestamp_pb2.Timestamp()
    ts.FromDatetime(value if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None))
    return ts


def _trace_client(ctx: Any) -> Any:
    from app.providers.google import clients

    return clients.trace(ctx)


def _list_sync(ctx: Any, filters: Optional[Dict[str, Any]], page_size: int, page_token: Optional[str]) -> Dict[str, Any]:
    from google.cloud import trace_v1

    f = dict(filters or {})
    req = trace_v1.ListTracesRequest(
        project_id=ctx.project,
        view=trace_v1.ListTracesRequest.ViewType.ROOTSPAN,
        page_size=max(1, min(int(page_size or 50), 100)),
        page_token=page_token or "",
        filter=build_filter(f),
        order_by="start desc",
    )
    if f.get("start_time"):
        req.start_time = _ts(f["start_time"])
    if f.get("end_time"):
        req.end_time = _ts(f["end_time"])
    pager = _trace_client(ctx).list_traces(request=req)
    page = next(iter(pager.pages), None)
    items = []
    for t in getattr(page, "traces", []) if page is not None else []:
        spans = [map_span(s) for s in t.spans]
        items.append(summarise(t.trace_id, spans))
    return {"items": items, "next_page_token": (getattr(page, "next_page_token", "") or None) if page is not None else None}


async def list_traces(ctx: Any, filters: Optional[Dict[str, Any]] = None, page_size: int = 50, page_token: Optional[str] = None) -> Dict[str, Any]:
    try:
        return await asyncio.to_thread(_list_sync, ctx, filters, page_size, page_token)
    except Exception as exc:
        raise from_google_exception(exc) from exc


def _offloaded(ctx: Any, trace_id: str) -> Dict[str, Dict[str, Any]]:
    """{insertId: {key, value}} for the trace's offloaded attributes."""
    from app.providers.google import clients

    out: Dict[str, Dict[str, Any]] = {}
    try:
        flt = f'logName="projects/{ctx.project}/logs/mdat-spans" AND trace="projects/{ctx.project}/traces/{trace_id}"'
        for entry in clients.logging_client(ctx).list_entries(filter_=flt, page_size=500):
            payload = getattr(entry, "payload", None) or {}
            if isinstance(payload, dict):
                out[entry.insert_id] = payload
    except Exception as exc:
        logger.info("offloaded attributes for %s unavailable: %s", trace_id, exc)
    return out


def merge_offloaded(spans: List[Dict[str, Any]], offloaded: Dict[str, Dict[str, Any]]) -> None:
    for s in spans:
        for k, v in list(s["attributes"].items()):
            if isinstance(v, str) and v.startswith(OFFLOAD_PREFIX):
                hit = offloaded.get(v[len(OFFLOAD_PREFIX):])
                if hit is not None:
                    s["attributes"][k] = hit.get("value")


def _get_sync(ctx: Any, trace_id: str) -> Dict[str, Any]:
    from google.cloud import trace_v1

    try:
        t = _trace_client(ctx).get_trace(request=trace_v1.GetTraceRequest(project_id=ctx.project, trace_id=trace_id))
    except Exception as exc:
        err = from_google_exception(exc)
        if err.status == 404:
            raise NotFound(message="Trace not found") from exc
        raise err from exc
    spans = [map_span(s) for s in t.spans]
    if any(isinstance(v, str) and v.startswith(OFFLOAD_PREFIX) for s in spans for v in s["attributes"].values()):
        merge_offloaded(spans, _offloaded(ctx, trace_id))
    spans.sort(key=lambda s: s["start_time_ns"])
    return {"trace": summarise(trace_id, spans), "spans": spans}


async def get_trace(ctx: Any, trace_id: str) -> Dict[str, Any]:
    return await asyncio.to_thread(_get_sync, ctx, trace_id)


async def list_spans(ctx: Any, trace_id: str, page_size: int = 200, page_token: Optional[str] = None) -> Dict[str, Any]:
    data = await get_trace(ctx, trace_id)
    start = int(page_token or 0)
    size = max(1, int(page_size or 200))
    spans = data["spans"][start:start + size]
    nxt = start + size if start + size < len(data["spans"]) else None
    return {"items": spans, "next_page_token": str(nxt) if nxt is not None else None}
