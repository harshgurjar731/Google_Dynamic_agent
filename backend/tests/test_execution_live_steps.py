"""Live step progress of Temporal runs comes from workflow events, not the trace: the trace lands only when the run
ends, so a page fed only by it shows nothing until then. Pins the event folding (``workflow_engine.executions``),
how the trace is merged in, and the history fallback. Events are hand-written or derived from canned Temporal
history JSON by ``providers.temporal.executions.activity_events_from_history``; no Temporal server."""
from __future__ import annotations

import asyncio
import base64
import json

import pytest

from app.providers.temporal.executions import activity_events_from_history
from app.services.temporal_workflows_compiler import _fn_name, step_id_for_activity
from app.services.workflow_engine import executions as ex
from app.services.workflow_engine.executions import ExecutionStep

WF = "claims-review"
T0 = 1_765_180_800_000  # 2025-12-08T08:00:00Z in milliseconds
# an em dash garbled twice: read as cp1252, then (cp1252 has no 0x9D) as latin-1
EM_DASH_TWICE = "—".encode("utf-8").decode("cp1252").encode("utf-8").decode("latin-1")


def run(coro):
    return asyncio.run(coro)


def _ev(etype, task, step, offset_s, **extra):
    return {"event_type": etype, "task_id": task, "activity_name": _fn_name(WF, step),
            "timestamp_ms": T0 + offset_s * 1000, **extra}


# --------------------------------------------------------------------------- canned Temporal history
def _payload(value):
    return {"payloads": [{"metadata": {"encoding": base64.b64encode(b"json/plain").decode()},
                          "data": base64.b64encode(json.dumps(value).encode()).decode()}]}


def _at(offset_s):
    from datetime import datetime, timezone

    return datetime.fromtimestamp((T0 + offset_s * 1000) / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _history(fail_score=True):
    events = [
        {"eventId": "1", "eventTime": _at(0), "eventType": "EVENT_TYPE_WORKFLOW_EXECUTION_STARTED"},
        {"eventId": "5", "eventTime": _at(1), "eventType": "EVENT_TYPE_ACTIVITY_TASK_SCHEDULED",
         "activityTaskScheduledEventAttributes": {"activityId": "1", "activityType": {"name": _fn_name(WF, "fetch")},
                                                  "input": _payload({"claim_id": "C-1"})}},
        {"eventId": "6", "eventTime": _at(2), "eventType": "EVENT_TYPE_ACTIVITY_TASK_STARTED",
         "activityTaskStartedEventAttributes": {"scheduledEventId": "5", "attempt": 1}},
        {"eventId": "7", "eventTime": _at(4), "eventType": "EVENT_TYPE_ACTIVITY_TASK_COMPLETED",
         "activityTaskCompletedEventAttributes": {"scheduledEventId": "5", "result": _payload({"amount": 120})}},
        {"eventId": "11", "eventTime": _at(5), "eventType": "EVENT_TYPE_ACTIVITY_TASK_SCHEDULED",
         "activityTaskScheduledEventAttributes": {"activityId": "2", "activityType": {"name": _fn_name(WF, "score")},
                                                  "input": _payload({"amount": 120})}},
        {"eventId": "12", "eventTime": _at(6), "eventType": "EVENT_TYPE_ACTIVITY_TASK_STARTED",
         "activityTaskStartedEventAttributes": {"scheduledEventId": "11", "attempt": 3,
                                                "lastFailure": {"message": "quota exceeded"}}},
    ]
    if fail_score:
        events += [
            {"eventId": "13", "eventTime": _at(9), "eventType": "EVENT_TYPE_ACTIVITY_TASK_FAILED",
             "activityTaskFailedEventAttributes": {"scheduledEventId": "11", "failure": {
                 "message": f"Scoring model refused {EM_DASH_TWICE} the claim has no policy",
                 "applicationFailureInfo": {"type": "ValueError"}}}},
            {"eventId": "15", "eventTime": _at(10), "eventType": "EVENT_TYPE_WORKFLOW_EXECUTION_FAILED",
             "workflowExecutionFailedEventAttributes": {"failure": {
                 "message": "Activity task failed", "cause": {
                     "message": f"Scoring model refused {EM_DASH_TWICE} the claim has no policy"}}}},
        ]
    return {"events": events}


# --------------------------------------------------------------------------- folding
def test_the_step_id_follows_the_compilers_naming():
    assert _fn_name(WF, "score") == "run_claims_review_score"
    assert step_id_for_activity("run_claims_review_score", WF) == "score"
    assert step_id_for_activity("run_other_thing", WF) == "other_thing"
    assert step_id_for_activity(_fn_name(WF, "a-b"), WF, ["a-b", "a_b"]) == "a-b"  # the exact step wins
    steps, _ = ex.steps_from_workflow_events([_ev("ACTIVITY_TASK_STARTED", "1", "fetch", 0)], WF)
    assert steps[0].id == "fetch" and steps[0].attributes["activity"] == "run_claims_review_fetch"


def test_a_running_step_shows_before_the_run_ends():
    events = [_ev("EVENT_TYPE_ACTIVITY_TASK_STARTED", "1", "fetch", 0, attempt=1, input={"value": {"claim_id": "C-1"}})]
    [step], failure = ex.steps_from_workflow_events(events, WF)
    assert step.status == "RUNNING" and step.start_time_ms == T0 and step.end_time_ms is None
    assert json.loads(step.input_preview) == {"claim_id": "C-1"} and failure is None
    events.append(_ev("ACTIVITY_TASK_COMPLETED", "1", "fetch", 3, result={"value": {"amount": 120}}))
    [step], _ = ex.steps_from_workflow_events(events, WF)
    assert step.status == "COMPLETED" and step.duration_ms == 3000 and json.loads(step.output_preview) == {"amount": 120}


def test_a_retry_and_a_final_failure_carry_the_error():
    retry = {"message": "Activity task failed", "cause": {"message": "quota exceeded"}}
    events = [_ev("ACTIVITY_TASK_STARTED", "2", "score", 0, attempt=1),
              _ev("ACTIVITY_TASK_RETRYING", "2", "score", 1, failure=retry)]
    [step], _ = ex.steps_from_workflow_events(events, WF)
    assert step.status == "RETRYING_AFTER_ERROR" and step.error == "quota exceeded"
    assert step.status in ex.ACTIVE_STATUSES and not ex.is_terminal(step.status)
    final = events + [_ev("ACTIVITY_TASK_STARTED", "2", "score", 2, attempt=2),
                      _ev("ACTIVITY_TASK_FAILED", "2", "score", 4, failure={"message": "no policy for claim"})]
    [step], _ = ex.steps_from_workflow_events(final, WF)
    assert step.status == "FAILED" and step.error == "no policy for claim" and step.attributes["attempt"] == 2
    recovered = events + [_ev("ACTIVITY_TASK_COMPLETED", "2", "score", 5, result={"value": 1})]
    [step], _ = ex.steps_from_workflow_events(recovered, WF)
    assert step.status == "COMPLETED" and step.error is None and step.attributes["previous_failure"] == "quota exceeded"
    timed_out = [_ev("ACTIVITY_TASK_TIMED_OUT", "3", "notify", 0)]
    assert ex.steps_from_workflow_events(timed_out, WF)[0][0].error == "Activity failed"


def test_the_trace_only_fills_in_and_never_duplicates():
    live, _ = ex.steps_from_workflow_events([_ev("ACTIVITY_TASK_STARTED", "1", "fetch", 0),
                                             _ev("ACTIVITY_TASK_STARTED", "2", "score", 1)], WF)
    trace = [ExecutionStep(id="fetch", name="fetch", status="COMPLETED", input_preview="from trace",
                           output_preview="out", parallel_group="g1", attributes={"app.kind": "step", "task_id": "x"}),
             ExecutionStep(id="unrelated", name="unrelated", status="COMPLETED")]
    merged = ex._merge_trace_detail(live, trace)
    assert [s.id for s in merged] == ["fetch", "score"]  # nothing added from the trace
    fetch = merged[0]
    assert fetch.status == "RUNNING"  # the live status wins
    assert (fetch.input_preview, fetch.output_preview, fetch.parallel_group) == ("from trace", "out", "g1")
    assert fetch.attributes["task_id"] == "1" and fetch.attributes["app.kind"] == "step"  # live attributes win


@pytest.mark.parametrize("value,expected", [
    (1_765_180_800, T0), (T0, T0), (T0 * 1000, T0), (T0 * 1_000_000, T0), (str(T0), T0),
    ("2025-12-08T08:00:00Z", T0), ("2025-12-08T08:00:00.000+00:00", T0), (None, None), ("not a time", None),
])
def test_event_timestamps_are_parsed_in_any_unit(value, expected):
    assert ex._event_ms(value) == expected


# --------------------------------------------------------------------------- history
def test_the_history_gives_the_steps_and_the_real_error():
    events = activity_events_from_history(_history())
    assert [(e["event_type"], e["task_id"]) for e in events] == [
        ("ACTIVITY_TASK_SCHEDULED", "1"), ("ACTIVITY_TASK_STARTED", "1"), ("ACTIVITY_TASK_COMPLETED", "1"),
        ("ACTIVITY_TASK_SCHEDULED", "2"), ("ACTIVITY_TASK_STARTED", "2"), ("ACTIVITY_TASK_FAILED", "2")]
    live, _ = ex.steps_from_workflow_events(events, WF)
    assert [(s.id, s.status) for s in live] == [("fetch", "COMPLETED"), ("score", "FAILED")]
    assert json.loads(live[0].output_preview) == {"amount": 120} and live[0].duration_ms == 3000  # scheduled at +1 s, completed at +4 s
    steps, failure = ex.steps_from_history(_history(), WF)
    assert [(s.name, s.status) for s in steps] == [("fetch", "COMPLETED"), ("score", "FAILED")]
    assert steps[1].attributes["attempt"] == 3 and steps[1].attributes["previous_failure"] == "quota exceeded"
    assert failure == f"Scoring model refused {EM_DASH_TWICE} the claim has no policy"  # the cause, not the wrapper
    assert ex.repair_text(failure) == "Scoring model refused — the claim has no policy"
    assert json.loads(steps[0].input_preview) == {"claim_id": "C-1"}


def test_repair_text_leaves_clean_text_alone():
    for clean in ("Plain ASCII.", "Café — naïve façade", "日本語のエラー", "", None):
        assert ex.repair_text(clean) == clean
    once = "—".encode("utf-8").decode("cp1252")
    assert ex.repair_text(f"a {once} b") == "a — b"


def test_generic_failures_are_recognised():
    assert ex.is_generic_failure("Activity task failed") and ex.is_generic_failure(None)
    assert ex.is_generic_failure("Workflow execution failed: see cause")
    assert not ex.is_generic_failure("no policy for claim")


# --------------------------------------------------------------------------- fetch_execution
@pytest.fixture
def remote(monkeypatch):
    state = {"describe": {"execution_id": "e1", "workflow_name": WF, "status": "RUNNING",
                          "start_time": "2025-12-08T08:00:00Z", "end_time": None, "result": None},
             "events": [], "trace": [], "history": {"events": []}, "history_calls": 0}

    async def describe(execution_id):
        return dict(state["describe"])

    async def events(execution_id):
        return list(state["events"])

    async def trace(execution_id):
        return list(state["trace"])

    async def history(execution_id):
        state["history_calls"] += 1
        return state["history"]

    async def query(execution_id, name, payload=None):
        raise RuntimeError("no query handler")

    monkeypatch.setattr(ex, "_temporal_execution", describe)
    monkeypatch.setattr(ex, "fetch_workflow_events", events)
    monkeypatch.setattr(ex, "fetch_progress_steps", trace)
    monkeypatch.setattr(ex, "fetch_history", history)
    monkeypatch.setattr(ex, "send_query", query)
    return state


def test_fetch_execution_uses_events_while_running(remote):
    remote["events"] = [_ev("ACTIVITY_TASK_STARTED", "1", "fetch", 0)]
    detail = run(ex.fetch_execution("e1"))
    assert detail.status == "RUNNING" and detail.source == "temporal"
    assert [(s.id, s.status) for s in detail.steps] == [("fetch", "RUNNING")]
    assert remote["history_calls"] == 0  # the history is the last resort
    assert run(ex.fetch_execution("e1", with_steps=False)).steps == []


def test_fetch_execution_falls_back_to_the_history(remote):
    remote["describe"].update(status="FAILED", end_time="2025-12-08T08:00:10Z")
    remote["events"] = [{"event_type": "WORKFLOW_EXECUTION_FAILED", "timestamp_ms": T0 + 10_000,
                         "failure": {"message": "Workflow execution failed"}}]
    remote["history"] = _history()
    detail = run(ex.fetch_execution("e1"))
    assert remote["history_calls"] == 1
    assert [(s.name, s.status) for s in detail.steps] == [("fetch", "COMPLETED"), ("score", "FAILED")]
    assert detail.error == "Scoring model refused — the claim has no policy"  # the history's cause, repaired
    assert detail.steps[1].error == "Scoring model refused — the claim has no policy"
    assert detail.total_duration_ms == 10_000


def test_a_generic_workflow_failure_gives_way_to_the_failed_steps_error(remote):
    remote["describe"].update(status="FAILED", end_time="2025-12-08T08:00:10Z")
    remote["events"] = [_ev("ACTIVITY_TASK_STARTED", "2", "score", 0),
                        _ev("ACTIVITY_TASK_FAILED", "2", "score", 2, failure={"message": "no policy for claim"}),
                        {"event_type": "WORKFLOW_EXECUTION_FAILED", "timestamp_ms": T0 + 3000,
                         "failure": {"message": "Activity task failed"}}]
    detail = run(ex.fetch_execution("e1"))
    assert detail.error == "no policy for claim" and remote["history_calls"] == 0
    remote["describe"]["result"] = {"error": "Budget exceeded for this run"}
    assert run(ex.fetch_execution("e1")).error == "Budget exceeded for this run"  # a specific error is kept
