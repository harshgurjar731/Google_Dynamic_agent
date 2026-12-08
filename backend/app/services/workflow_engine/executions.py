"""One normalised view over the two places a workflow runs: Temporal and the local DAG engine.

Every function tries Temporal first (``providers.temporal.executions``), falls back
to the local store, and tags the result with ``source`` (``temporal`` or
``local``), so the frontend is written against one contract. Also: control
operations and a live SSE stream.

Trace step spans only land when they end (usually at the end of the run); the
activity events derived from Temporal history are written as the run happens, so
they drive the live timeline. When events and the trace both lack every activity,
the history is read directly. Tracing and events are observability: their failure
never takes the status stream down.
"""
from __future__ import annotations

import ast
import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {"COMPLETED", "FAILED", "CANCELLED", "CANCELED", "TERMINATED", "TIMED_OUT", "CONTINUED_AS_NEW"}
ACTIVE_STATUSES = {"PENDING", "RUNNING", "RETRYING_AFTER_ERROR"}
_GENERIC = ("activity task failed", "child workflow execution failed", "workflow execution failed")
_PREVIEW = 4000


# =========================================================================== status
def normalise_status(raw: Any) -> str:
    if raw is None:
        return "RUNNING"
    value = getattr(raw, "name", None) or getattr(raw, "value", None) or raw
    text = str(value)
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    text = text.strip().upper()
    if text.startswith("WORKFLOW_EXECUTION_STATUS_"):
        text = text[len("WORKFLOW_EXECUTION_STATUS_"):]
    if text == "CANCELED":
        return "CANCELLED"
    return text or "RUNNING"


def is_terminal(status: Any) -> bool:
    return normalise_status(status) in TERMINAL_STATUSES


# =========================================================================== serialisation
def safe_serialize(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, datetime):
        return obj.isoformat()
    if hasattr(obj, "model_dump"):
        try:
            return safe_serialize(obj.model_dump())
        except Exception:  # noqa: BLE001
            pass
    if hasattr(obj, "dict") and callable(obj.dict) and not isinstance(obj, dict):
        try:
            return safe_serialize(obj.dict())
        except Exception:  # noqa: BLE001
            pass
    if isinstance(obj, dict):
        return {str(k): safe_serialize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [safe_serialize(v) for v in obj]
    if isinstance(obj, str):
        text = obj.strip()
        if text[:1] in "{[" and text[-1:] in "}]":
            try:
                return safe_serialize(json.loads(text))
            except ValueError:
                try:
                    return safe_serialize(ast.literal_eval(text))
                except (ValueError, SyntaxError):
                    pass
        return obj
    return str(obj)


def unwrap_result(value: Any) -> Any:
    for _ in range(3):
        if isinstance(value, dict) and set(value.keys()) == {"result"}:
            value = value["result"]
        else:
            break
    return value


def _extract_result(obj: Any) -> Any:
    for attr in ("result", "output", "return_value", "data"):
        value = obj.get(attr) if isinstance(obj, dict) else getattr(obj, attr, None)
        if value is not None:
            return value
    return None


# =========================================================================== models
class ExecutionStep(BaseModel):
    id: str
    name: str
    status: str = "RUNNING"
    start_time_ms: Optional[int] = None
    end_time_ms: Optional[int] = None
    duration_ms: Optional[int] = None
    error: Optional[str] = None
    internal: bool = False
    attributes: Dict[str, Any] = Field(default_factory=dict)
    input_preview: Optional[str] = None
    output_preview: Optional[str] = None
    parallel_group: Optional[str] = None


class ExecutionDetail(BaseModel):
    execution_id: str
    workflow_name: Optional[str] = None
    status: str = "RUNNING"
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    result: Any = None
    error: Optional[str] = None
    root_execution_id: Optional[str] = None
    parent_execution_id: Optional[str] = None
    run_id: Optional[str] = None
    user_id: Optional[str] = None
    deployment_name: Optional[str] = None
    total_duration_ms: Optional[int] = None
    source: str = "temporal"
    steps: List[ExecutionStep] = Field(default_factory=list)


def _preview(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(safe_serialize(value), ensure_ascii=False, default=str)
    return text[:_PREVIEW]


def _iso_ms(ms: Optional[int]) -> Optional[str]:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat() if ms else None


def _parse_iso_ms(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    try:
        return int(datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


# =========================================================================== failure text
def _innermost_message(failure: Any) -> Optional[str]:
    message = None
    node = failure
    for _ in range(20):
        if not isinstance(node, dict):
            break
        if node.get("message"):
            message = node["message"]
        node = node.get("cause")
    return message


def is_generic_failure(message: Optional[str]) -> bool:
    return not message or any(g in str(message).lower() for g in _GENERIC)


def repair_text(text: Optional[str]) -> Optional[str]:
    if not isinstance(text, str) or not text:
        return text
    current = text
    for _ in range(2):
        try:
            fixed = current.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            try:
                fixed = current.encode("latin-1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                break
        if fixed == current:
            break
        current = fixed
    return current


# =========================================================================== trace progress
async def fetch_progress_steps(execution_id: str) -> List[ExecutionStep]:
    """Step spans of the execution's trace, as steps (empty on any failure)."""
    try:
        from app.providers.context import current_context
        from app.providers.google import trace_reader
        from app.providers.temporal.executions import trace_id_for

        data = await trace_reader.get_trace(current_context(), trace_id_for(execution_id))
    except Exception as exc:  # noqa: BLE001
        logger.debug("trace for %s unavailable: %s", execution_id, exc)
        return []
    steps: List[ExecutionStep] = []
    for span in data.get("spans") or []:
        attrs = span.get("attributes") or {}
        if attrs.get("app.kind") != "step" and not str(span.get("name", "")).startswith("step "):
            continue
        step = _step_from_progress_event(span)
        if step is not None:
            steps.append(step)
    return steps


def _flat(value: Any) -> Any:
    if isinstance(value, dict) and set(value.keys()) & {"stringValue", "intValue", "boolValue", "value"} and len(value) == 1:
        return next(iter(value.values()))
    return value


def _step_from_progress_event(span: Dict[str, Any]) -> Optional[ExecutionStep]:
    attrs = {k: _flat(v) for k, v in (span.get("attributes") or {}).items()}
    step_id = attrs.get("app.step.id") or str(span.get("name", "")).replace("step ", "", 1)
    if not step_id:
        return None
    start = int((span.get("start_time_ns") or 0) / 1_000_000) or None
    end = int((span.get("end_time_ns") or 0) / 1_000_000) or None
    status = str(attrs.get("app.step.status") or "").upper()
    status = {"COMPLETED": "COMPLETED", "FAILED": "FAILED"}.get(status, "FAILED" if span.get("status") == "ERROR" else
                                                                 ("COMPLETED" if end else "RUNNING"))

    def first(keys: Tuple[str, ...]) -> Optional[str]:
        for k in keys:
            if attrs.get(k):
                return _preview(attrs[k])
        return None

    return ExecutionStep(
        id=step_id, name=step_id, status=status, start_time_ms=start, end_time_ms=end,
        duration_ms=int(attrs.get("app.step.duration_ms") or 0) or (end - start if end and start else None),
        error=attrs.get("app.step.error") or None, attributes=attrs,
        input_preview=first(("app.step.input", "input", "query", "arguments")),
        output_preview=first(("app.step.output", "output", "result")),
        parallel_group=attrs.get("app.step.parallel_group") or None,
    )


# =========================================================================== live events
def _event_ms(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return _parse_iso_ms(str(value))
    if v > 1e17:
        return int(v / 1e6)
    if v > 1e14:
        return int(v / 1e3)
    if v > 1e11:
        return int(v)
    return int(v * 1000)


async def fetch_workflow_events(execution_id: str) -> List[Dict[str, Any]]:
    from app.providers.temporal import executions as tex

    history = await tex.history_json(execution_id)
    events = tex.activity_events_from_history(history)
    for ev in (history or {}).get("events") or []:
        if (ev.get("eventType") or "").endswith("WORKFLOW_EXECUTION_FAILED"):
            attrs = ev.get("workflowExecutionFailedEventAttributes") or {}
            events.append({"event_type": "WORKFLOW_EXECUTION_FAILED", "timestamp_ms": _event_ms(ev.get("eventTime")),
                           "failure": attrs.get("failure")})
    return sorted(events, key=lambda e: _event_ms(e.get("timestamp_ms")) or 0)


def _payload_value(container: Any) -> Any:
    if isinstance(container, dict) and "value" in container:
        return container["value"]
    return container


def steps_from_workflow_events(events: List[Dict[str, Any]], wf_name: Optional[str]) -> Tuple[List[ExecutionStep], Optional[str]]:
    from app.services.temporal_workflows_compiler import step_id_for_activity

    steps: Dict[str, ExecutionStep] = {}
    order: List[str] = []
    workflow_failure: Optional[str] = None
    for ev in events:
        etype = str(ev.get("event_type") or "").replace("EVENT_TYPE_", "")
        if etype == "WORKFLOW_EXECUTION_FAILED":
            workflow_failure = _innermost_message(ev.get("failure")) or workflow_failure
            continue
        if not etype.startswith("ACTIVITY_TASK_"):
            continue
        task = str(ev.get("task_id") or "")
        name = ev.get("activity_name") or ""
        sid = step_id_for_activity(name, wf_name or "") if name else task
        ts = _event_ms(ev.get("timestamp_ms"))
        step = steps.get(task)
        if step is None:
            step = ExecutionStep(id=sid or task, name=sid or name or task, status="RUNNING", start_time_ms=ts,
                                 attributes={"activity": name, "task_id": task})
            steps[task] = step
            order.append(task)
        if ev.get("input") is not None and step.input_preview is None:
            step.input_preview = _preview(_payload_value(ev.get("input")))
        if etype == "ACTIVITY_TASK_STARTED":
            step.status = "RUNNING"
            step.start_time_ms = step.start_time_ms or ts
            step.attributes["attempt"] = ev.get("attempt")
        elif etype == "ACTIVITY_TASK_RETRYING":
            step.status = "RETRYING_AFTER_ERROR"
            step.error = _innermost_message(ev.get("failure")) or step.error  # why it is being retried
        elif etype == "ACTIVITY_TASK_COMPLETED":
            step.status = "COMPLETED"
            step.end_time_ms = ts
            step.output_preview = _preview(_payload_value(ev.get("result")))
            if step.error:  # an earlier attempt failed; the step itself did not
                step.attributes["previous_failure"] = step.error
                step.error = None
        elif etype in ("ACTIVITY_TASK_FAILED", "ACTIVITY_TASK_TIMED_OUT", "ACTIVITY_TASK_CANCELED"):
            step.status = "FAILED"
            step.end_time_ms = ts
            step.error = _innermost_message(ev.get("failure")) or "Activity failed"
        if step.start_time_ms and step.end_time_ms:
            step.duration_ms = step.end_time_ms - step.start_time_ms
    return [steps[t] for t in order], workflow_failure


def _merge_trace_detail(live: List[ExecutionStep], trace: List[ExecutionStep]) -> List[ExecutionStep]:
    by_id = {t.id: t for t in trace}
    for step in live:
        t = by_id.get(step.id)
        if t is None:
            continue
        step.input_preview = step.input_preview or t.input_preview
        step.output_preview = step.output_preview or t.output_preview
        step.error = step.error or t.error
        step.parallel_group = step.parallel_group or t.parallel_group
        step.attributes = {**t.attributes, **step.attributes}
    return live


# =========================================================================== history (last resort)
def steps_from_history(history: Dict[str, Any], wf_name: Optional[str]) -> Tuple[List[ExecutionStep], Optional[str]]:
    from app.providers.temporal.executions import decode_payloads
    from app.services.temporal_workflows_compiler import step_id_for_activity

    steps: Dict[str, ExecutionStep] = {}
    order: List[str] = []
    failure: Optional[str] = None
    for ev in (history or {}).get("events") or []:
        etype = str(ev.get("eventType") or "")
        if etype.startswith("EVENT_TYPE_"):
            etype = etype[len("EVENT_TYPE_"):]
        etype = etype.upper()
        attrs = next((v for k, v in ev.items() if k.endswith("EventAttributes") and isinstance(v, dict)), {})
        ts = _event_ms(ev.get("eventTime"))
        if etype == "WORKFLOW_EXECUTION_FAILED":
            failure = _innermost_message(attrs.get("failure")) or failure
            continue
        if etype == "ACTIVITY_TASK_SCHEDULED":
            eid = str(ev.get("eventId"))
            name = (attrs.get("activityType") or {}).get("name") or ""
            sid = step_id_for_activity(name, wf_name or "")
            steps[eid] = ExecutionStep(id=f"history:{eid}", name=sid or name, status="RUNNING", start_time_ms=ts,
                                       attributes={"source": "history", "activity": name, "step_id": sid},
                                       input_preview=_preview(decode_payloads(attrs.get("input"))))
            order.append(eid)
            continue
        sched = str(attrs.get("scheduledEventId") or "")
        step = steps.get(sched)
        if step is None:
            continue
        if etype == "ACTIVITY_TASK_STARTED":
            step.attributes["attempt"] = attrs.get("attempt")
            if attrs.get("lastFailure"):
                step.attributes["previous_failure"] = _innermost_message(attrs.get("lastFailure"))
        elif etype == "ACTIVITY_TASK_COMPLETED":
            step.status = "COMPLETED"
            step.end_time_ms = ts
            step.output_preview = _preview(decode_payloads(attrs.get("result")))
        elif etype in ("ACTIVITY_TASK_FAILED", "ACTIVITY_TASK_TIMED_OUT", "ACTIVITY_TASK_CANCELED"):
            step.status = "FAILED"
            step.end_time_ms = ts
            step.error = _innermost_message(attrs.get("failure")) or etype.replace("_", " ").lower()
        if step.start_time_ms and step.end_time_ms:
            step.duration_ms = step.end_time_ms - step.start_time_ms
    return [steps[e] for e in order], failure


async def fetch_history(execution_id: str) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex

    return await tex.history_json(execution_id)


async def _history_steps(execution_id: str, wf_name: Optional[str]) -> Tuple[List[ExecutionStep], Optional[str]]:
    try:
        return steps_from_history(await fetch_history(execution_id), wf_name)
    except Exception as exc:  # noqa: BLE001
        logger.debug("history for %s unavailable: %s", execution_id, exc)
        return [], None


# =========================================================================== execution detail
async def _temporal_execution(execution_id: str) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex

    return await tex.describe(execution_id, with_result=True)


def _detail_from_local_run(run: Any) -> ExecutionDetail:
    status = normalise_status(getattr(run.status, "value", run.status))
    start = run.start_time.isoformat() if run.start_time else None
    end = run.end_time.isoformat() if run.end_time else None
    steps = []
    for r in run.step_results:
        start_ms = r.started_at_ms
        end_ms = start_ms + r.duration_ms if start_ms and r.duration_ms else None
        steps.append(ExecutionStep(id=r.step_id, name=r.step_id,
                                   status={"running": "RUNNING", "completed": "COMPLETED"}.get(r.status, "FAILED"),
                                   start_time_ms=start_ms, end_time_ms=end_ms, duration_ms=r.duration_ms, error=r.error,
                                   input_preview=r.input_preview, output_preview=r.output_preview))
    result = run.result if is_terminal(status) else None
    error = run.result.get("error") if isinstance(run.result, dict) and status != "COMPLETED" else None
    total = None
    if run.start_time and run.end_time:
        total = int((run.end_time - run.start_time).total_seconds() * 1000)
    return ExecutionDetail(execution_id=run.execution_id, workflow_name=run.workflow_name, status=status,
                           start_time=start, end_time=end, result=safe_serialize(result), error=error,
                           root_execution_id=run.execution_id, total_duration_ms=total, source="local", steps=steps)


async def fetch_execution(execution_id: str, with_steps: bool = True) -> Optional[ExecutionDetail]:
    try:
        d = await _temporal_execution(execution_id)
    except Exception as exc:  # noqa: BLE001
        from app.services.workflow_engine import engine

        run = engine.get_execution(execution_id)
        if run is None:
            logger.debug("execution %s not found remotely (%s) or locally", execution_id, exc)
            return None
        return _detail_from_local_run(run)

    status = normalise_status(d.get("status"))
    result = d.get("result")
    error = None
    if isinstance(result, dict) and set(result.keys()) == {"error"} and status != "COMPLETED":
        error, result = result["error"], None
    detail = ExecutionDetail(
        execution_id=d.get("execution_id") or execution_id, workflow_name=d.get("workflow_name"), status=status,
        start_time=d.get("start_time"), end_time=d.get("end_time"), result=safe_serialize(unwrap_result(result)),
        error=error, root_execution_id=d.get("root_execution_id"), parent_execution_id=d.get("parent_execution_id"),
        run_id=d.get("run_id"), user_id=d.get("user_id"), deployment_name=d.get("deployment_name"), source="temporal",
    )
    start_ms, end_ms = _parse_iso_ms(detail.start_time), _parse_iso_ms(detail.end_time)
    if start_ms and end_ms:
        detail.total_duration_ms = end_ms - start_ms

    workflow_failure = None
    if with_steps:
        events, trace = await asyncio.gather(fetch_workflow_events(execution_id), fetch_progress_steps(execution_id),
                                             return_exceptions=True)
        events = events if isinstance(events, list) else []
        trace = trace if isinstance(trace, list) else []
        live, workflow_failure = steps_from_workflow_events(events, detail.workflow_name)
        steps = _merge_trace_detail(live, trace) if live else trace
        if not steps:
            steps, hist_failure = await _history_steps(execution_id, detail.workflow_name)
            if hist_failure and is_generic_failure(workflow_failure):
                workflow_failure = hist_failure
        detail.steps = steps

    if status == "COMPLETED" and detail.result is None:
        for q in ("get_last_result", "get_result"):
            try:
                value = await send_query(execution_id, q)
                if value.get("result") is not None:
                    detail.result = safe_serialize(unwrap_result(value["result"]))
                    break
            except Exception:  # noqa: BLE001
                continue
    if status in ("FAILED", "TIMED_OUT"):
        if not detail.error:
            detail.error = workflow_failure
        if is_generic_failure(detail.error):
            last_failed = next((s.error for s in reversed(detail.steps) if s.status == "FAILED" and s.error), None)
            if last_failed:
                detail.error = last_failed
    detail.error = repair_text(detail.error)
    for s in detail.steps:
        s.error = repair_text(s.error)
    return detail


async def fetch_trace_summary(execution_id: str) -> Optional[Dict[str, Any]]:
    from app.providers.context import current_context
    from app.providers.google import trace_reader
    from app.providers.temporal.executions import trace_id_for

    try:
        return (await trace_reader.get_trace(current_context(), trace_id_for(execution_id))).get("trace")
    except Exception as exc:  # noqa: BLE001
        logger.debug("trace summary for %s: %s", execution_id, exc)
        return None


async def fetch_trace_events(execution_id: str) -> List[Dict[str, Any]]:
    from app.providers.context import current_context
    from app.providers.google import trace_reader
    from app.providers.temporal.executions import trace_id_for

    try:
        return (await trace_reader.get_trace(current_context(), trace_id_for(execution_id))).get("spans") or []
    except Exception as exc:  # noqa: BLE001
        logger.debug("trace events for %s: %s", execution_id, exc)
        return []


async def fetch_trace_otel(execution_id: str) -> Dict[str, Any]:
    from app.providers.temporal.executions import trace_id_for

    return {"trace_id": trace_id_for(execution_id), "spans": await fetch_trace_events(execution_id)}


async def fetch_trace_info(execution_id: str) -> Dict[str, Any]:
    from app.providers.temporal.executions import trace_id_for

    summary = await fetch_trace_summary(execution_id)
    return {"trace_id": trace_id_for(execution_id), "available": summary is not None, "summary": summary}


async def fetch_logs(execution_id: str, since: int = 0, limit: Optional[int] = None) -> Dict[str, Any]:
    from app.services.workflow_engine import execution_logs

    if execution_logs.has_logs(execution_id):
        return {"source": "local", "lines": execution_logs.get(execution_id, since, limit),
                "next_seq": execution_logs.next_seq(execution_id)}
    spans = await fetch_trace_events(execution_id)
    lines = []
    for s in spans:
        logs = (s.get("attributes") or {}).get("app.logs")
        if logs:
            for line in str(logs).splitlines():
                lines.append({"seq": len(lines) + 1, "message": line, "step_id": (s.get("attributes") or {}).get("app.step.id")})
    return {"source": "temporal" if lines else "none", "lines": lines[since:], "next_seq": len(lines) + 1}


# =========================================================================== listing
def _local_item(run: Any) -> Dict[str, Any]:
    return {"execution_id": run.execution_id, "workflow_name": run.workflow_name,
            "status": normalise_status(getattr(run.status, "value", run.status)),
            "start_time": run.start_time.isoformat() if run.start_time else None,
            "end_time": run.end_time.isoformat() if run.end_time else None, "source": "local"}


async def list_runs(workflow_name: Optional[str] = None, status: Optional[str] = None, search: Optional[str] = None,
                    user_id: Optional[str] = None, page_size: int = 50, page_token: Optional[str] = None) -> Dict[str, Any]:
    from app.auth.context import current_workspace_id
    from app.providers.temporal import executions as tex
    from app.services.workflow_engine import engine

    remote_available = True
    items: List[Dict[str, Any]] = []
    next_token = None
    try:
        page = await tex.list_runs(current_workspace_id(), workflow_name, status, search, user_id, page_size, page_token)
        page = unwrap_result(page) if isinstance(page, dict) and "result" in page else page
        raw = page.get("items") or page.get("runs") or page.get("executions") or page.get("data") or []
        items = [{**safe_serialize(r), "status": normalise_status(r.get("status")), "source": "temporal"} for r in raw]
        next_token = page.get("next_page_token")
    except Exception as exc:  # noqa: BLE001
        remote_available = False
        logger.debug("remote run listing unavailable: %s", exc)
    if not page_token:
        seen = {i["execution_id"] for i in items}
        runs = engine.list_executions_for_workflow(workflow_name) if workflow_name else engine.list_executions()
        for run in runs:
            item = _local_item(run)
            if item["execution_id"] in seen:
                continue
            if status and item["status"] != normalise_status(status):
                continue
            if search and search.lower() not in item["execution_id"].lower():
                continue
            items.append(item)
    items.sort(key=lambda i: i.get("start_time") or "", reverse=True)
    return {"executions": items, "next_page_token": next_token, "count": len(items), "remote_available": remote_available}


async def workflow_metrics(name: Optional[str] = None, start: Optional[datetime] = None,
                           end: Optional[datetime] = None) -> Dict[str, Any]:
    from app.auth.context import current_workspace_id
    from app.providers.temporal import executions as tex

    data = await tex.metrics(current_workspace_id(), name, start, end)
    out = {k: (v.get("value") if isinstance(v, dict) and "value" in v else v) for k, v in (data or {}).items()}
    out["available"] = True
    return out


# =========================================================================== control
async def send_signal(execution_id: str, name: str, payload: Any = None) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex

    try:
        await tex.signal(execution_id, name, payload)
        return {"delivered": True, "execution_id": execution_id, "signal": name}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Signal %s to %s failed: %s", name, execution_id, exc)
        return {"delivered": False, "execution_id": execution_id, "signal": name, "error": str(exc)}


async def send_query(execution_id: str, name: str, payload: Any = None) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex

    return {"execution_id": execution_id, "query": name, "result": safe_serialize(await tex.query(execution_id, name, payload))}


async def send_update(execution_id: str, name: str, payload: Any = None) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex

    return {"execution_id": execution_id, "update": name, "result": safe_serialize(await tex.update(execution_id, name, payload))}


async def _stop(execution_id: str, terminate: bool, reason: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex
    from app.services.workflow_engine import engine

    run = engine._execution_store.get(execution_id)
    if run is not None:
        if engine.request_stop(execution_id, terminate=terminate):
            return {"execution_id": execution_id, "accepted": True, "source": "local"}
        status = normalise_status(getattr(run.status, "value", run.status))
        return {"execution_id": execution_id, "accepted": False, "source": "local",
                "message": f"Execution already {status}."}
    if terminate:
        await tex.terminate(execution_id, reason)
    else:
        await tex.cancel(execution_id)
    return {"execution_id": execution_id, "accepted": True, "source": "temporal"}


async def cancel(execution_id: str) -> Dict[str, Any]:
    return await _stop(execution_id, terminate=False)


async def terminate(execution_id: str, reason: Optional[str] = None) -> Dict[str, Any]:
    return await _stop(execution_id, terminate=True, reason=reason)


async def reset(execution_id: str, event_id: int, reason: Optional[str] = None, exclude_signals: bool = False,
                exclude_updates: bool = False) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex

    result = await tex.reset(execution_id, event_id, reason, exclude_signals, exclude_updates)
    return safe_serialize(result) if result is not None else {"execution_id": execution_id, "reset": True}


async def _batch(ids: List[str], terminate_: bool, reason: Optional[str] = None) -> Dict[str, Any]:
    from app.providers.temporal import executions as tex
    from app.services.workflow_engine import engine

    local = [i for i in ids if i in engine._execution_store]
    remote = [i for i in ids if i not in engine._execution_store]
    results: Dict[str, Any] = {"local": {}, "remote": {}}
    for i in local:
        results["local"][i] = engine.request_stop(i, terminate=terminate_)
    if remote:
        results["remote"] = await (tex.batch_terminate(remote, reason) if terminate_ else tex.batch_cancel(remote))
    return results


async def batch_cancel(execution_ids: List[str]) -> Dict[str, Any]:
    return await _batch(execution_ids, False)


async def batch_terminate(execution_ids: List[str], reason: Optional[str] = None) -> Dict[str, Any]:
    return await _batch(execution_ids, True, reason)


# =========================================================================== live stream
def _signature(detail: ExecutionDetail) -> str:
    data = detail.model_dump()
    data.pop("total_duration_ms", None)
    return json.dumps(data, sort_keys=True, default=str)


async def stream_execution(execution_id: str) -> AsyncIterator[Tuple[str, Any]]:
    from app.services.workflow_engine import execution_logs

    queue: "asyncio.Queue[Tuple[str, Any]]" = asyncio.Queue()
    log_interval = 0.5

    async def _pump_status() -> None:
        started = time.monotonic()
        polls = 0
        missing = 0
        last = None
        while time.monotonic() - started < 3600:
            polls += 1
            try:
                detail = await fetch_execution(execution_id)
            except Exception as exc:  # noqa: BLE001
                logger.debug("status poll for %s: %s", execution_id, exc)
                detail = None
            if detail is None:
                missing += 1
                if missing >= 10:
                    await queue.put(("done", {"execution_id": execution_id, "status": "NOT_FOUND"}))
                    return
            else:
                missing = 0
                sig = _signature(detail)
                if sig != last:
                    last = sig
                    await queue.put(("execution_update", detail.model_dump()))
                if is_terminal(detail.status):
                    await queue.put(("done", {"execution_id": execution_id, "status": detail.status}))
                    return
            await asyncio.sleep(1 if polls <= 30 else 3)
        await queue.put(("done", {"execution_id": execution_id, "status": "TIMED_OUT"}))

    async def _pump_workflow_stream() -> None:
        from app.providers.temporal import executions as tex

        last_event_id = 0
        for _attempt in range(4):
            try:
                async for item in tex.stream_events(execution_id, last_event_id):
                    if not item:
                        continue
                    last_event_id = max(last_event_id, int(item.get("event_id") or 0))
                    if item.get("type") == "workflow_event":
                        await queue.put(("workflow_event", item.get("event")))
                    elif item.get("type") == "workflow_closed":
                        return
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow stream for %s: %s", execution_id, exc)
                await asyncio.sleep(1)

    async def _pump_logs() -> None:
        seq = 0
        while True:
            lines = execution_logs.get(execution_id, since=seq)
            if lines:
                seq = lines[-1]["seq"]
                await queue.put(("log", {"lines": lines, "next_seq": seq + 1}))
            await asyncio.sleep(log_interval)

    tasks = [asyncio.ensure_future(_pump_status()), asyncio.ensure_future(_pump_workflow_stream()),
             asyncio.ensure_future(_pump_logs())]
    try:
        while True:
            try:
                event, payload = await asyncio.wait_for(queue.get(), timeout=20)
            except asyncio.TimeoutError:
                yield "ping", {"t": time.time()}
                continue
            if event == "done":
                await asyncio.sleep(log_interval)  # let the log pump publish the last lines
                while not queue.empty():
                    ev, pl = queue.get_nowait()
                    if ev in ("log", "execution_update", "workflow_event"):
                        yield ev, pl
                yield "done", payload
                return
            yield event, payload
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
