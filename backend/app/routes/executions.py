"""The HTTP API for workflow executions, modelled on the platform's workflow-executions
contract: listing, detail, steps, history, traces, logs, live SSE, signals, queries and
updates, cancel, terminate, reset and per-workflow metrics. Local DAG-engine runs and
Temporal-hosted runs are merged. ``main.py`` includes this router before
``routes/workflows.py``; the literal batch routes are declared before
``/{execution_id}`` so "cancel" is never read as an id. ``signal_name``/``payload`` are
accepted as aliases of ``name``/``input`` for clients built against the older API."""
import json
from datetime import datetime
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services.workflow_engine import executions as exec_service

router = APIRouter(tags=["executions"])
_PREFIX = "/workflows/executions"


class BatchRequest(BaseModel):
    execution_ids: List[str] = Field(default_factory=list)
    reason: Optional[str] = None


class InvocationRequest(BaseModel):
    name: Optional[str] = None
    signal_name: Optional[str] = None
    input: Any = None
    payload: Any = None

    def handler(self, default: Optional[str] = None) -> Optional[str]:
        return self.name or self.signal_name or default

    def body(self) -> Any:
        return self.input if self.input is not None else self.payload


class TerminateRequest(BaseModel):
    reason: Optional[str] = None


class ResetRequest(BaseModel):
    event_id: int
    reason: Optional[str] = None
    exclude_signals: bool = False
    exclude_updates: bool = False


def _sse(event: str, data: Any) -> str:
    payload = json.dumps(data, default=str).replace("\n", "\ndata: ")
    return f"event: {event}\ndata: {payload}\n\n"


def _http_error(e: Exception, what: str) -> HTTPException:
    text = str(e)
    low = text.lower()
    if "404" in low or "not found" in low:
        return HTTPException(status_code=404, detail=f"{what} not found.")
    if "409" in low or "already" in low:
        return HTTPException(status_code=409, detail=text)
    return HTTPException(status_code=502, detail=f"{what} failed: {e}")


def _dump(obj: Any) -> Any:
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else obj


# --------------------------------------------------------------------------- list and batch
@router.get(_PREFIX)
async def list_executions(workflow_identifier: Optional[str] = None, status: Optional[str] = None,
                          search: Optional[str] = None, user_id: Optional[str] = None,
                          page_size: int = Query(50, ge=1, le=200),
                          next_page_token: Optional[str] = None) -> Dict[str, Any]:
    try:
        return await exec_service.list_runs(workflow_identifier, status, search, user_id, page_size, next_page_token)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Listing executions")


@router.post(f"{_PREFIX}/cancel")
async def batch_cancel(body: BatchRequest) -> Dict[str, Any]:
    if not body.execution_ids:
        raise HTTPException(status_code=422, detail="Give at least one execution id.")
    return await exec_service.batch_cancel(body.execution_ids)


@router.post(f"{_PREFIX}/terminate")
async def batch_terminate(body: BatchRequest) -> Dict[str, Any]:
    if not body.execution_ids:
        raise HTTPException(status_code=422, detail="Give at least one execution id.")
    return await exec_service.batch_terminate(body.execution_ids, body.reason)


# --------------------------------------------------------------------------- one execution
@router.get(f"{_PREFIX}/{{execution_id}}")
async def get_execution(execution_id: str, with_steps: bool = True) -> Any:
    try:
        detail = await exec_service.fetch_execution(execution_id, with_steps=with_steps)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Execution")
    if detail is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    return _dump(detail)


@router.get(f"{_PREFIX}/{{execution_id}}/steps")
async def get_steps(execution_id: str, include_internal: bool = False) -> Dict[str, Any]:
    try:
        steps = await exec_service.fetch_progress_steps(execution_id)
        if not steps:
            detail = await exec_service.fetch_execution(execution_id, with_steps=True)
            if detail is None:
                raise HTTPException(status_code=404, detail="Execution not found.")
            steps = list(getattr(detail, "steps", None) or [])
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Execution steps")
    rows = [_dump(s) for s in steps if include_internal or not getattr(s, "internal", False)]
    return {"execution_id": execution_id, "steps": rows, "count": len(rows)}


@router.get(f"{_PREFIX}/{{execution_id}}/history")
async def get_history(execution_id: str, decode_payloads: bool = True) -> Dict[str, Any]:
    try:
        history = await exec_service.fetch_history(execution_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Execution history")
    if not decode_payloads:
        return history
    return exec_service.safe_serialize(history)


@router.get(f"{_PREFIX}/{{execution_id}}/trace/info")
async def trace_info(execution_id: str) -> Dict[str, Any]:
    try:
        return await exec_service.fetch_trace_info(execution_id)
    except Exception as exc:  # noqa: BLE001 - never fails
        return {"available": False, "detail": str(exc)[:300]}


@router.get(f"{_PREFIX}/{{execution_id}}/trace/summary")
async def trace_summary(execution_id: str) -> Any:
    try:
        summary = await exec_service.fetch_trace_summary(execution_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Trace")
    if summary is None:
        raise HTTPException(status_code=404, detail="Trace not found.")
    return summary


def _merge_events(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[Any, Dict[str, Any]] = {}
    order: List[Any] = []
    for ev in events:
        key = ev.get("id")
        if key is None:
            key = ("_", len(order))
        if key not in merged:
            merged[key] = dict(ev)
            order.append(key)
        else:
            merged[key].update({k: v for k, v in ev.items() if v is not None})
    return [merged[k] for k in order]


@router.get(f"{_PREFIX}/{{execution_id}}/trace/events")
async def trace_events(execution_id: str, merge_same_id_events: bool = False,
                       include_internal_events: bool = False) -> Dict[str, Any]:
    try:
        events = await exec_service.fetch_trace_events(execution_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Trace")
    if not include_internal_events:
        events = [e for e in events if not e.get("internal")]
    if merge_same_id_events:
        events = _merge_events(events)
    return {"execution_id": execution_id, "events": events, "count": len(events)}


@router.get(f"{_PREFIX}/{{execution_id}}/trace/otel")
async def trace_otel(execution_id: str) -> Dict[str, Any]:
    try:
        return await exec_service.fetch_trace_otel(execution_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Trace")


@router.get(f"{_PREFIX}/{{execution_id}}/logs")
async def get_logs(execution_id: str, limit: int = Query(500, ge=1, le=5000), since: int = 0) -> Dict[str, Any]:
    try:
        return await exec_service.fetch_logs(execution_id, since=since, limit=limit)
    except Exception:  # noqa: BLE001 - pollable: an empty answer, never an error
        return {"execution_id": execution_id, "logs": [], "next_seq": since, "source": "none"}


@router.get(f"{_PREFIX}/{{execution_id}}/stream")
async def stream(execution_id: str) -> StreamingResponse:
    async def _generate() -> AsyncIterator[str]:
        try:
            async for event, data in exec_service.stream_execution(execution_id):
                yield _sse(event, _dump(data))
        except Exception as exc:  # noqa: BLE001
            yield _sse("error", {"message": str(exc)[:500]})
            yield _sse("done", {"status": "FAILED"})

    return StreamingResponse(_generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                                      "Connection": "keep-alive"})


@router.post(f"{_PREFIX}/{{execution_id}}/signals")
async def send_signal(execution_id: str, body: InvocationRequest) -> Dict[str, Any]:
    try:
        return await exec_service.send_signal(execution_id, body.handler("user_message"), body.body())
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Signal")


@router.post(f"{_PREFIX}/{{execution_id}}/signal", include_in_schema=False)
async def send_signal_alias(execution_id: str, body: InvocationRequest) -> Dict[str, Any]:
    return await send_signal(execution_id, body)


@router.post(f"{_PREFIX}/{{execution_id}}/queries")
async def send_query(execution_id: str, body: InvocationRequest) -> Dict[str, Any]:
    name = body.handler()
    if not name:
        raise HTTPException(status_code=422, detail="A handler 'name' is required.")
    try:
        return await exec_service.send_query(execution_id, name, body.body())
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Query")


@router.post(f"{_PREFIX}/{{execution_id}}/updates")
async def send_update(execution_id: str, body: InvocationRequest) -> Dict[str, Any]:
    name = body.handler()
    if not name:
        raise HTTPException(status_code=422, detail="A handler 'name' is required.")
    try:
        return await exec_service.send_update(execution_id, name, body.body())
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Update")


@router.post(f"{_PREFIX}/{{execution_id}}/cancel")
async def cancel(execution_id: str) -> Dict[str, Any]:
    try:
        return await exec_service.cancel(execution_id)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Cancel")


@router.post(f"{_PREFIX}/{{execution_id}}/terminate")
async def terminate(execution_id: str, body: Optional[TerminateRequest] = None) -> Dict[str, Any]:
    try:
        return await exec_service.terminate(execution_id, body.reason if body else None)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Terminate")


@router.post(f"{_PREFIX}/{{execution_id}}/reset")
async def reset(execution_id: str, body: ResetRequest) -> Dict[str, Any]:
    try:
        return await exec_service.reset(execution_id, body.event_id, body.reason, body.exclude_signals,
                                        body.exclude_updates)
    except Exception as exc:  # noqa: BLE001
        raise _http_error(exc, "Reset")


# --------------------------------------------------------------------------- metrics
def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Not an ISO-8601 time: {value}")


@router.get("/workflows/{name}/metrics")
async def workflow_metrics(name: str, start_time: Optional[str] = None,
                           end_time: Optional[str] = None) -> Dict[str, Any]:
    start, end = _parse_time(start_time), _parse_time(end_time)
    try:
        return await exec_service.workflow_metrics(name, start, end)
    except Exception as exc:  # noqa: BLE001
        return {"workflow_name": name, "available": False, "detail": str(exc)[:300], "total": None,
                "succeeded": None, "failed": None, "success_rate": None, "error_rate": None,
                "latency_ms": None, "retry_rate": None}
