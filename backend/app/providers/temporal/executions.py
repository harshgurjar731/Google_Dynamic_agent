"""Operations on Temporal workflow executions, returning the raw shapes that
``services/workflow_engine/executions.py`` normalises.

Status names are Temporal's (RUNNING, COMPLETED, FAILED, CANCELED, TERMINATED,
TIMED_OUT, CONTINUED_AS_NEW). ``RPCError NOT_FOUND`` becomes ``NotFound`` (callers
fall back to the local store). ``handle.result()`` is only called when ``describe``
says the run is terminal, with a 2 s timeout. Payloads use the default (JSON) data
converter.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Dict, List, Optional

from app.config import settings
from app.providers.errors import InvalidRequest, NotFound, from_google_exception

logger = logging.getLogger(__name__)

TERMINAL = {"COMPLETED", "FAILED", "CANCELED", "TERMINATED", "TIMED_OUT", "CONTINUED_AS_NEW"}
EXECUTION_TIMEOUT = timedelta(hours=24)
RESULT_TIMEOUT = 2.0
MAX_PAGE = 200
BATCH_CONCURRENCY = 8
METRICS_SAMPLE = 500
STATUS_QUERY = {
    "RUNNING": "Running", "COMPLETED": "Completed", "FAILED": "Failed", "CANCELED": "Canceled",
    "CANCELLED": "Canceled", "TERMINATED": "Terminated", "TIMED_OUT": "TimedOut", "CONTINUED_AS_NEW": "ContinuedAsNew",
}
ACTIVITY_EVENTS = {
    "EVENT_TYPE_ACTIVITY_TASK_SCHEDULED": "ACTIVITY_TASK_SCHEDULED",
    "EVENT_TYPE_ACTIVITY_TASK_STARTED": "ACTIVITY_TASK_STARTED",
    "EVENT_TYPE_ACTIVITY_TASK_COMPLETED": "ACTIVITY_TASK_COMPLETED",
    "EVENT_TYPE_ACTIVITY_TASK_FAILED": "ACTIVITY_TASK_FAILED",
    "EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT": "ACTIVITY_TASK_TIMED_OUT",
    "EVENT_TYPE_ACTIVITY_TASK_CANCELED": "ACTIVITY_TASK_CANCELED",
}


# --------------------------------------------------------------------------- helpers
async def _client() -> Any:
    from app.providers.temporal.client import get_client

    return await get_client()


def _map_error(exc: BaseException) -> BaseException:
    try:
        from temporalio.service import RPCError, RPCStatusCode

        if isinstance(exc, RPCError) and exc.status == RPCStatusCode.NOT_FOUND:
            return NotFound(message="Workflow execution not found")
    except ImportError:
        pass
    return from_google_exception(exc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _quote(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _status_name(status: Any) -> Optional[str]:
    if status is None:
        return None
    name = getattr(status, "name", None) or str(status)
    return name.replace("WORKFLOW_EXECUTION_STATUS_", "")


def _sa(desc: Any, name: str) -> Optional[str]:
    try:
        from app.providers.temporal.client import SEARCH_ATTRIBUTES

        v = desc.typed_search_attributes.get(getattr(SEARCH_ATTRIBUTES, name))
        if v is not None:
            return v
    except Exception:
        pass
    raw = (getattr(desc, "search_attributes", None) or {}).get(name)
    if isinstance(raw, list):
        return raw[0] if raw else None
    return raw


def _decode_payload(p: Dict[str, Any]) -> Any:
    data = p.get("data")
    if data is None:
        return None
    try:
        raw = base64.b64decode(data)
    except Exception:
        return data
    enc = ""
    try:
        enc = base64.b64decode((p.get("metadata") or {}).get("encoding", "")).decode("utf-8")
    except Exception:
        pass
    if enc == "binary/null":
        return None
    text = raw.decode("utf-8", errors="replace")
    if enc.startswith("json"):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


def decode_payloads(container: Optional[Dict[str, Any]]) -> Any:
    payloads = (container or {}).get("payloads") or []
    values = [_decode_payload(p) for p in payloads]
    if not values:
        return None
    return values[0] if len(values) == 1 else values


def _ms(ts: Optional[str]) -> Optional[int]:
    if not ts:
        return None
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


# --------------------------------------------------------------------------- start / describe
async def start(workflow_name: str, inputs: Optional[Dict[str, Any]] = None, execution_id: Optional[str] = None, task_queue: Optional[str] = None,
                workspace_id: Optional[str] = None, user_id: Optional[str] = None) -> Dict[str, Any]:
    from temporalio.common import SearchAttributePair, TypedSearchAttributes

    from app.providers.models import new_id
    from app.providers.temporal.client import SEARCH_ATTRIBUTES

    client = await _client()
    eid = execution_id or new_id("exec")
    queue = task_queue or settings.DEPLOYMENT_NAME
    pairs = [SearchAttributePair(SEARCH_ATTRIBUTES.WorkflowName, workflow_name), SearchAttributePair(SEARCH_ATTRIBUTES.DeploymentName, queue)]
    if workspace_id:
        pairs.append(SearchAttributePair(SEARCH_ATTRIBUTES.WorkspaceId, workspace_id))
    if user_id:
        pairs.append(SearchAttributePair(SEARCH_ATTRIBUTES.UserId, str(user_id)))
    try:
        handle = await client.start_workflow(
            workflow_name, {"variables": inputs or {}}, id=eid, task_queue=queue,
            execution_timeout=EXECUTION_TIMEOUT, search_attributes=TypedSearchAttributes(pairs),
        )
    except Exception as exc:
        raise _map_error(exc) from exc
    return {"execution_id": handle.id, "run_id": handle.result_run_id or getattr(handle, "run_id", None), "workflow_name": workflow_name,
            "deployment_name": queue, "status": "RUNNING"}


async def describe(execution_id: str, with_result: bool = True) -> Dict[str, Any]:
    client = await _client()
    handle = client.get_workflow_handle(execution_id)
    try:
        d = await handle.describe()
    except Exception as exc:
        raise _map_error(exc) from exc
    status = _status_name(d.status)
    out: Dict[str, Any] = {
        "execution_id": d.id,
        "workflow_name": getattr(d, "workflow_type", None) or _sa(d, "WorkflowName"),
        "status": status,
        "start_time": _iso(d.start_time),
        "end_time": _iso(d.close_time),
        "run_id": d.run_id,
        "parent_execution_id": getattr(d, "parent_id", None),
        "root_execution_id": getattr(d, "root_id", None) or d.id,
        "user_id": _sa(d, "UserId"),
        "workspace_id": _sa(d, "WorkspaceId"),
        "deployment_name": _sa(d, "DeploymentName") or getattr(d, "task_queue", None),
        "history_length": getattr(d, "history_length", None),
    }
    if with_result and status in TERMINAL:
        res = await result(execution_id, status)
        if res is not None:
            out["result"] = res
    return out


async def result(execution_id: str, status: Optional[str] = None) -> Any:
    """The run's result (or failure message) for a terminal run; None otherwise."""
    client = await _client()
    handle = client.get_workflow_handle(execution_id)
    if status is None:
        status = (await describe(execution_id, with_result=False))["status"]
    if status not in TERMINAL:
        return None
    try:
        return await asyncio.wait_for(handle.result(), timeout=RESULT_TIMEOUT)
    except asyncio.TimeoutError:
        return None
    except Exception as exc:
        cause = getattr(exc, "cause", None)
        return {"error": str(cause or exc) or type(exc).__name__}


async def history_json(execution_id: str) -> Dict[str, Any]:
    client = await _client()
    try:
        history = await client.get_workflow_handle(execution_id).fetch_history()
    except Exception as exc:
        raise _map_error(exc) from exc
    return history.to_json_dict()


def activity_events_from_history(history: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Activity events as the ``ACTIVITY_TASK_*`` dicts ``steps_from_workflow_events`` folds."""
    scheduled: Dict[str, Dict[str, Any]] = {}
    out: List[Dict[str, Any]] = []
    for ev in (history or {}).get("events") or []:
        etype = ev.get("eventType") or ""
        kind = ACTIVITY_EVENTS.get(etype) or ACTIVITY_EVENTS.get("EVENT_TYPE_" + etype.upper())
        if kind is None:
            continue
        eid = str(ev.get("eventId"))
        ts = _ms(ev.get("eventTime"))
        if kind == "ACTIVITY_TASK_SCHEDULED":
            attrs = ev.get("activityTaskScheduledEventAttributes") or {}
            info = {"name": (attrs.get("activityType") or {}).get("name"), "activity_id": attrs.get("activityId"), "input": decode_payloads(attrs.get("input"))}
            scheduled[eid] = info
            out.append({"event_type": kind, "task_id": attrs.get("activityId") or eid, "activity_name": info["name"], "timestamp_ms": ts,
                        "attempt": 1, "input": {"value": info["input"]}, "result": None, "failure": None})
            continue
        key = {
            "ACTIVITY_TASK_STARTED": "activityTaskStartedEventAttributes",
            "ACTIVITY_TASK_COMPLETED": "activityTaskCompletedEventAttributes",
            "ACTIVITY_TASK_FAILED": "activityTaskFailedEventAttributes",
            "ACTIVITY_TASK_TIMED_OUT": "activityTaskTimedOutEventAttributes",
            "ACTIVITY_TASK_CANCELED": "activityTaskCanceledEventAttributes",
        }[kind]
        attrs = ev.get(key) or {}
        sched = scheduled.get(str(attrs.get("scheduledEventId")), {})
        failure = attrs.get("failure")
        out.append({
            "event_type": kind,
            "task_id": sched.get("activity_id") or str(attrs.get("scheduledEventId")),
            "activity_name": sched.get("name"),
            "timestamp_ms": ts,
            "attempt": int(attrs.get("attempt") or 1),
            "input": {"value": sched.get("input")},
            "result": {"value": decode_payloads(attrs.get("result"))} if kind == "ACTIVITY_TASK_COMPLETED" else None,
            "failure": ({"message": failure.get("message"), "type": (failure.get("applicationFailureInfo") or {}).get("type")} if failure else
                        ({"message": "Activity timed out"} if kind == "ACTIVITY_TASK_TIMED_OUT" else None)),
        })
    return out


async def stream_events(execution_id: str, after_event_id: int = 0) -> AsyncIterator[Dict[str, Any]]:
    """Long-poll new history events; yields activity events as they happen until the run closes."""
    from temporalio.api.enums.v1 import EventType
    from temporalio.client import WorkflowHistory

    client = await _client()
    handle = client.get_workflow_handle(execution_id)
    closed = {
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED, EventType.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED,
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_CANCELED, EventType.EVENT_TYPE_WORKFLOW_EXECUTION_TERMINATED,
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_TIMED_OUT, EventType.EVENT_TYPE_WORKFLOW_EXECUTION_CONTINUED_AS_NEW,
    }
    seen: List[Any] = []
    emitted = 0
    try:
        async for ev in handle.fetch_history_events(wait_new_event=True):
            seen.append(ev)  # earlier events are kept so completions can find their scheduled event
            mapped = activity_events_from_history(WorkflowHistory(execution_id, list(seen)).to_json_dict())
            new, emitted = mapped[emitted:], len(mapped)
            if ev.event_id > after_event_id:
                for item in new:
                    yield {"type": "workflow_event", "event_id": ev.event_id, "event": item}
            if ev.event_type in closed:
                yield {"type": "workflow_closed", "event_id": ev.event_id}
                return
    except Exception as exc:
        raise _map_error(exc) from exc


# --------------------------------------------------------------------------- listing
def build_query(ws: Optional[str], workflow_name: Optional[str] = None, status: Optional[str] = None, search: Optional[str] = None,
                user_id: Optional[str] = None) -> str:
    parts: List[str] = []
    if ws:
        parts.append(f"WorkspaceId = '{_quote(ws)}'")
    if workflow_name:
        parts.append(f"WorkflowType = '{_quote(workflow_name)}'")
    if status:
        st = STATUS_QUERY.get(str(status).upper())
        if st is None:
            raise InvalidRequest(status=422, message=f"Unknown status {status}")
        parts.append(f"ExecutionStatus = '{st}'")
    if user_id:
        parts.append(f"UserId = '{_quote(str(user_id))}'")
    if search:
        parts.append(f"WorkflowId STARTS_WITH '{_quote(search)}'")
    # No ORDER BY: SQL visibility (PostgreSQL, and SQLite in the dev server) rejects it; its fixed order is open
    # runs first, then by close time and start time, newest first.
    return " AND ".join(parts)


def _list_item(w: Any) -> Dict[str, Any]:
    return {
        "execution_id": w.id,
        "workflow_name": w.workflow_type,
        "status": _status_name(w.status),
        "start_time": _iso(w.start_time),
        "end_time": _iso(w.close_time),
        "run_id": w.run_id,
        "parent_execution_id": getattr(w, "parent_id", None),
        "user_id": _sa(w, "UserId"),
        "deployment_name": _sa(w, "DeploymentName") or getattr(w, "task_queue", None),
    }


async def list_runs(ws: Optional[str], workflow_name: Optional[str] = None, status: Optional[str] = None, search: Optional[str] = None,
                    user_id: Optional[str] = None, page_size: int = 50, page_token: Optional[str] = None) -> Dict[str, Any]:
    client = await _client()
    size = max(1, min(int(page_size or 50), MAX_PAGE))
    token = base64.urlsafe_b64decode(page_token.encode("ascii")) if page_token else None
    try:
        it = client.list_workflows(build_query(ws, workflow_name, status, search, user_id), page_size=size, next_page_token=token)
        await it.fetch_next_page(page_size=size)
        items = [_list_item(w) for w in (it.current_page or [])]
        nxt = it.next_page_token
    except Exception as exc:
        raise _map_error(exc) from exc
    return {"items": items, "next_page_token": base64.urlsafe_b64encode(nxt).decode("ascii") if nxt else None}


async def metrics(ws: Optional[str], workflow_name: Optional[str] = None, start_time: Optional[datetime] = None,
                  end_time: Optional[datetime] = None) -> Dict[str, Any]:
    client = await _client()
    base = build_query(ws, workflow_name)
    window: List[str] = []
    if start_time:
        window.append(f"StartTime >= '{_iso(start_time)}'")
    if end_time:
        window.append(f"StartTime <= '{_iso(end_time)}'")
    scope = " AND ".join([p for p in [base] + window if p])
    counts: Dict[str, int] = {}
    try:
        for name, st in (("running", "Running"), ("completed", "Completed"), ("failed", "Failed"), ("canceled", "Canceled"),
                         ("terminated", "Terminated"), ("timed_out", "TimedOut")):
            q = f"{scope} AND ExecutionStatus = '{st}'" if scope else f"ExecutionStatus = '{st}'"
            counts[name] = int((await client.count_workflows(q)).count)
        durations: List[float] = []
        closed_q = f"{scope} AND CloseTime IS NOT NULL" if scope else "CloseTime IS NOT NULL"
        async for w in client.list_workflows(closed_q, limit=METRICS_SAMPLE):
            if w.start_time and w.close_time:
                durations.append((w.close_time - w.start_time).total_seconds())
    except Exception as exc:
        raise _map_error(exc) from exc
    total = sum(counts.values())
    return {
        "total": total,
        "counts": counts,
        "average_duration_seconds": round(sum(durations) / len(durations), 3) if durations else None,
        "sampled": len(durations),
    }


# --------------------------------------------------------------------------- interaction
async def signal(execution_id: str, name: str, payload: Any = None) -> None:
    client = await _client()
    try:
        handle = client.get_workflow_handle(execution_id)
        if payload is None:
            await handle.signal(name)
        else:
            await handle.signal(name, payload)
    except Exception as exc:
        raise _map_error(exc) from exc


async def query(execution_id: str, name: str, payload: Any = None) -> Any:
    client = await _client()
    try:
        handle = client.get_workflow_handle(execution_id)
        return await (handle.query(name) if payload is None else handle.query(name, payload))
    except Exception as exc:
        raise _map_error(exc) from exc


async def update(execution_id: str, name: str, payload: Any = None) -> Any:
    client = await _client()
    try:
        handle = client.get_workflow_handle(execution_id)
        return await (handle.execute_update(name) if payload is None else handle.execute_update(name, payload))
    except Exception as exc:
        raise _map_error(exc) from exc


async def cancel(execution_id: str) -> None:
    client = await _client()
    try:
        await client.get_workflow_handle(execution_id).cancel()
    except Exception as exc:
        raise _map_error(exc) from exc


async def terminate(execution_id: str, reason: Optional[str] = None) -> None:
    client = await _client()
    try:
        await client.get_workflow_handle(execution_id).terminate(reason=reason or "Terminated from the platform")
    except Exception as exc:
        raise _map_error(exc) from exc


async def reset(execution_id: str, event_id: int, reason: Optional[str] = None, exclude_signals: bool = False,
                exclude_updates: bool = False) -> Dict[str, Any]:
    from temporalio.api.common.v1 import WorkflowExecution
    from temporalio.api.enums.v1 import ResetReapplyExcludeType
    from temporalio.api.workflowservice.v1 import ResetWorkflowExecutionRequest

    client = await _client()
    excludes = []
    if exclude_signals:
        excludes.append(ResetReapplyExcludeType.RESET_REAPPLY_EXCLUDE_TYPE_SIGNAL)
    if exclude_updates:
        excludes.append(ResetReapplyExcludeType.RESET_REAPPLY_EXCLUDE_TYPE_UPDATE)
    try:
        resp = await client.workflow_service.reset_workflow_execution(ResetWorkflowExecutionRequest(
            namespace=settings.TEMPORAL_NAMESPACE,
            workflow_execution=WorkflowExecution(workflow_id=execution_id),
            reason=reason or "Reset from the platform",
            workflow_task_finish_event_id=int(event_id),
            request_id=str(uuid.uuid4()),
            reset_reapply_exclude_types=excludes,
        ))
    except Exception as exc:
        raise _map_error(exc) from exc
    return {"execution_id": execution_id, "run_id": resp.run_id}


async def _batch(ids: List[str], op) -> Dict[str, Any]:
    sem = asyncio.Semaphore(BATCH_CONCURRENCY)
    done: List[str] = []
    failed: Dict[str, str] = {}

    async def one(eid: str) -> None:
        async with sem:
            try:
                await op(eid)
                done.append(eid)
            except Exception as exc:
                failed[eid] = getattr(exc, "message", None) or str(exc)

    await asyncio.gather(*(one(i) for i in ids))
    return {"succeeded": done, "failed": failed}


async def batch_cancel(execution_ids: List[str]) -> Dict[str, Any]:
    return await _batch(list(execution_ids), cancel)


async def batch_terminate(execution_ids: List[str], reason: Optional[str] = None) -> Dict[str, Any]:
    return await _batch(list(execution_ids), lambda eid: terminate(eid, reason))


def trace_id_for(execution_id: str) -> str:
    """Deterministic 32-hex trace id for an execution (the worker's root span uses the same)."""
    import hashlib

    return hashlib.sha256(f"trace:{execution_id}".encode("utf-8")).hexdigest()[:32]  # = tracing.execution_trace_hex
