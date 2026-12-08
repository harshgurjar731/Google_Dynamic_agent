"""The Temporal client, the workflow registry and the executions adapter (``app/providers/temporal/``).

Pure tests cover query building, payload decoding, the registry (temporary database), the connect backoff, TLS
options and the reset request. Integration tests run real workflows on a local Temporal dev server
(``WorkflowEnvironment.start_local``, with the app's search attributes registered first); they are skipped when the
dev server cannot be downloaded or started."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from temporalio import activity, workflow
from temporalio.common import SearchAttributeKey
from temporalio.service import RPCError, RPCStatusCode

from app import database
from app.config import settings
from app.providers import models as pmodels
from app.providers.errors import InvalidRequest, NotFound, Unavailable
from app.providers.temporal import client as tclient
from app.providers.temporal import executions as tex
from app.providers.temporal import registry
from app.services.workflow_engine import executions as ex
from tests.test_execution_live_steps import WF, _ev, _history

QUEUE = "test-claims-queue"
WS = "ws-claims"


# --------------------------------------------------------------------------- pure: queries and payloads
def test_list_queries_are_built_and_quoted():
    assert tex.build_query(None) == ""  # no ORDER BY: SQL visibility rejects it
    q = tex.build_query("ws-1", "claims-review", "cancelled", "exec_", "u-7")
    assert q == ("WorkspaceId = 'ws-1' AND WorkflowType = 'claims-review' AND ExecutionStatus = 'Canceled' AND "
                 "UserId = 'u-7' AND WorkflowId STARTS_WITH 'exec_'")
    assert tex.build_query("o'neil\\ws") == "WorkspaceId = 'o\\'neil\\\\ws'"
    assert "ExecutionStatus = 'TimedOut'" in tex.build_query(None, status="timed_out")
    with pytest.raises(InvalidRequest) as exc:
        tex.build_query(None, status="paused")
    assert exc.value.status == 422


def _p(encoding, data):
    return {"metadata": {"encoding": base64.b64encode(encoding.encode()).decode()},
            "data": base64.b64encode(data).decode()}


def test_payloads_decode_by_encoding():
    assert tex.decode_payloads({"payloads": [_p("json/plain", b'{"a": 1}')]}) == {"a": 1}
    assert tex.decode_payloads({"payloads": [_p("binary/null", b"")]}) is None
    assert tex.decode_payloads({"payloads": [_p("binary/plain", "café".encode())]}) == "café"
    assert tex.decode_payloads({"payloads": [_p("json/plain", b"1"), _p("json/plain", b'"two"')]}) == [1, "two"]
    assert tex.decode_payloads({"payloads": [_p("json/plain", b"not json")]}) == "not json"
    assert tex.decode_payloads(None) is None and tex.decode_payloads({"payloads": []}) is None


def test_history_events_fold_into_the_same_steps_as_hand_written_events():
    from_history, _ = ex.steps_from_workflow_events(tex.activity_events_from_history(_history()), WF)
    by_hand, _ = ex.steps_from_workflow_events([
        _ev("ACTIVITY_TASK_SCHEDULED", "1", "fetch", 1, input={"value": {"claim_id": "C-1"}}),
        _ev("ACTIVITY_TASK_STARTED", "1", "fetch", 2, attempt=1),
        _ev("ACTIVITY_TASK_COMPLETED", "1", "fetch", 4, result={"value": {"amount": 120}}),
        _ev("ACTIVITY_TASK_SCHEDULED", "2", "score", 5, input={"value": {"amount": 120}}),
        _ev("ACTIVITY_TASK_STARTED", "2", "score", 6, attempt=3),
        _ev("ACTIVITY_TASK_FAILED", "2", "score", 9,
            failure={"message": _history()["events"][-2]["activityTaskFailedEventAttributes"]["failure"]["message"]}),
    ], WF)

    def shape(steps):
        return [(s.id, s.status, s.start_time_ms, s.end_time_ms, s.duration_ms, s.input_preview, s.output_preview,
                 s.error, s.attributes.get("attempt")) for s in steps]

    assert shape(from_history) == shape(by_hand)
    timed = {"events": [
        {"eventId": "5", "eventType": "ACTIVITY_TASK_SCHEDULED",  # short event names are accepted too
         "activityTaskScheduledEventAttributes": {"activityId": "9", "activityType": {"name": "run_x_notify"}}},
        {"eventId": "6", "eventType": "EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT",
         "activityTaskTimedOutEventAttributes": {"scheduledEventId": "5"}}]}
    events = tex.activity_events_from_history(timed)
    assert events[1]["failure"] == {"message": "Activity timed out"} and events[1]["task_id"] == "9"


def test_not_found_becomes_not_found():
    err = tex._map_error(RPCError("workflow not found", RPCStatusCode.NOT_FOUND, b""))
    assert isinstance(err, NotFound)
    assert not isinstance(tex._map_error(RPCError("boom", RPCStatusCode.INTERNAL, b"")), NotFound)
    assert tex.trace_id_for("exec-1") == __import__("app.observability.tracing", fromlist=["x"]).execution_trace_hex(
        "exec-1")


# --------------------------------------------------------------------------- pure: the client
def test_tls_options(monkeypatch):
    pem = "-----BEGIN CERTIFICATE-----\nTHROWAWAY\n-----END CERTIFICATE-----"
    for name in ("TEMPORAL_TLS_CERT", "TEMPORAL_TLS_KEY", "TEMPORAL_TLS_CA", "TEMPORAL_API_KEY"):
        monkeypatch.setattr(settings, name, "")
    assert tclient.tls_config() is None
    monkeypatch.setattr(settings, "TEMPORAL_API_KEY", "placeholder-api-key")
    assert tclient.tls_config() is True  # Temporal Cloud API keys need TLS
    monkeypatch.setattr(settings, "TEMPORAL_TLS_CERT", pem)
    monkeypatch.setattr(settings, "TEMPORAL_TLS_CA", base64.b64encode(pem.encode()).decode())
    cfg = tclient.tls_config()
    assert cfg.client_cert == pem.encode() and cfg.server_root_ca_cert == pem.encode()
    assert cfg.client_private_key is None


def test_a_failed_connect_backs_off(monkeypatch):
    from temporalio.client import Client

    calls = []

    async def refuse(*a, **k):
        calls.append(a)
        raise ConnectionError("refused")

    monkeypatch.setattr(Client, "connect", staticmethod(refuse))
    tclient.forget()
    try:
        for _ in range(2):
            with pytest.raises(Unavailable, match="not reachable"):
                asyncio.run(tclient.get_client())
        assert len(calls) == 1  # the second try waits out the backoff without connecting
        assert tclient._backoff[settings.TEMPORAL_ADDRESS][1] == 1.0
        tclient.forget()
        with pytest.raises(Unavailable):
            asyncio.run(tclient.get_client())
        assert len(calls) == 2
    finally:
        tclient.forget()


def test_run_sync_works_inside_and_outside_a_loop():
    async def answer():
        return 42

    assert tclient.run_sync(answer()) == 42

    async def nested():
        return tclient.run_sync(answer(), timeout=5)

    assert asyncio.run(nested()) == 42


class _Service:
    def __init__(self):
        self.requests = []

    async def reset_workflow_execution(self, req):
        self.requests.append(req)
        return SimpleNamespace(run_id="run-new")

    async def describe_task_queue(self, req):
        self.requests.append(req)
        return SimpleNamespace(pollers=[SimpleNamespace(identity="worker@vm", last_access_time=SimpleNamespace(
            seconds=int(time.time()) - 600, nanos=0))])


def test_reset_sends_the_request_fields(monkeypatch):
    service = _Service()

    async def fake():
        return SimpleNamespace(workflow_service=service)

    monkeypatch.setattr(tclient, "get_client", fake)
    out = asyncio.run(tex.reset("exec-1", 7, exclude_signals=True, exclude_updates=True))
    assert out == {"execution_id": "exec-1", "run_id": "run-new"}
    [req] = service.requests
    assert req.namespace == settings.TEMPORAL_NAMESPACE and req.workflow_execution.workflow_id == "exec-1"
    assert req.workflow_task_finish_event_id == 7 and req.reason == "Reset from the platform"
    assert len(req.reset_reapply_exclude_types) == 2 and uuid.UUID(req.request_id)
    asyncio.run(tex.reset("exec-1", 9, reason="retry from step 2"))
    assert service.requests[1].reason == "retry from step 2" and not service.requests[1].reset_reapply_exclude_types


def test_waiting_for_a_poller_times_out_on_stale_pollers(monkeypatch):
    service = _Service()

    async def fake():
        return SimpleNamespace(workflow_service=service)

    monkeypatch.setattr(tclient, "get_client", fake)
    [p] = asyncio.run(registry.pollers(QUEUE))
    assert p["identity"] == "worker@vm"
    assert asyncio.run(registry.wait_for_poller(QUEUE, since=time.time(), timeout=0.05)) is False
    assert asyncio.run(registry.wait_for_poller(QUEUE, since=time.time() - 3600, timeout=5)) is True


# --------------------------------------------------------------------------- pure: the registry
@pytest.fixture
def registry_db(monkeypatch):
    path = os.path.join(tempfile.mkdtemp(prefix="registry_"), "r.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine, tables=[pmodels.WorkflowRegistry.__table__])
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    yield engine
    engine.dispose()


def test_registering_again_bumps_the_version(registry_db):
    first = registry.register(WS, "claims-review", display_name="Claims review", description="Scores claims")
    assert first["version"] == 1 and first["task_queue"] == settings.DEPLOYMENT_NAME and not first["archived"]
    again = registry.register(WS, "claims-review", task_queue="other-queue", module_sha256="abc")
    assert again["id"] == first["id"] and again["version"] == 2
    assert again["display_name"] == "Claims review" and again["description"] == "Scores claims"  # kept
    assert again["task_queue"] == "other-queue"
    elsewhere = registry.register("ws-other", "claims-review")
    assert elsewhere["id"] != first["id"] and elsewhere["display_name"] == "claims-review"
    assert registry.get_by_name(WS, "claims-review")["id"] == first["id"]
    assert registry.get_by_name("ws-none", "claims-review") is None
    archived = registry.archive(first["id"])
    assert archived["archived"] and registry.unarchive(first["id"])["archived"] is False
    registry.archive(first["id"])
    revived = registry.register(WS, "claims-review")
    assert revived["version"] == 3 and not revived["archived"]  # publishing again un-archives
    updated = registry.update(first["id"], display_name="Claims", available_in_chat_assistant=True)
    assert updated["display_name"] == "Claims" and updated["available_in_chat_assistant"]
    assert updated["description"] == "Scores claims"  # None leaves a field alone
    registry.delete(first["id"])
    with pytest.raises(NotFound):
        registry.get_by_id(first["id"])
    with pytest.raises(NotFound):
        registry.archive("wf_missing")


def test_registry_paging_is_by_cursor_and_stable(registry_db):
    ids = [registry.register(WS, f"flow-{i}")["id"] for i in range(5)]
    registry.register("ws-other", "flow-x")
    same = datetime(2026, 1, 1, 12, 0, 0)
    with registry_db.begin() as conn:  # two rows with the same creation time: the id breaks the tie
        conn.exec_driver_sql("UPDATE workflow_registry SET created_at=? WHERE workflow_id IN (?, ?)",
                             (same, ids[3], ids[4]))
    registry.archive(ids[0])
    seen, cursor, pages = [], None, 0
    while True:
        page = registry.list(WS, cursor=cursor, limit=2)
        seen += [r["id"] for r in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert pages == 3 and len(seen) == len(set(seen)) == 5
    assert seen[:2] == sorted([ids[3], ids[4]])  # oldest first
    created, wid = registry.decode_cursor(registry.encode_cursor(same, ids[3]))
    assert created == same and wid == ids[3]
    registry.register(WS, "flow-new")  # a new row never shifts a page already handed out
    assert [r["id"] for r in registry.list(WS, limit=2)["items"]] == seen[:2]
    live = registry.list(WS, include_archived=False)["items"]
    assert ids[0] not in {r["id"] for r in live} and len(live) == 5
    assert len(registry.list(None, limit=500)["items"]) == 7


# --------------------------------------------------------------------------- integration: a local dev server
@activity.defn(name="run_claims_review_fetch")
async def fetch_claim(args: dict) -> dict:
    return {"claim_id": args["claim_id"], "amount": 120}


@workflow.defn(name=WF)
class ClaimsReview:
    def __init__(self) -> None:
        self.approved = None
        self.notes: list = []

    @workflow.run
    async def run(self, payload: dict) -> dict:
        variables = payload["variables"]
        got = await workflow.execute_activity("run_claims_review_fetch", {"claim_id": variables["claim_id"]},
                                              start_to_close_timeout=timedelta(seconds=10))
        if variables.get("wait"):
            await workflow.wait_condition(lambda: self.approved is not None)
        return {"fetched": got, "approved": self.approved, "notes": self.notes}

    @workflow.signal
    def note(self, text: str) -> None:
        self.notes.append(text)

    @workflow.signal
    def approve(self) -> None:
        self.approved = True

    @workflow.query
    def state(self) -> dict:
        return {"approved": self.approved, "notes": list(self.notes)}

    @workflow.update
    def decide(self, value: bool) -> str:
        self.approved = value
        return "approved" if value else "rejected"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def temporal():
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import UnsandboxedWorkflowRunner, Worker

    try:
        env = await asyncio.wait_for(WorkflowEnvironment.start_local(
            namespace=settings.TEMPORAL_NAMESPACE,
            search_attributes=[SearchAttributeKey.for_keyword(n) for n in tclient.SEARCH_ATTRIBUTE_NAMES]), 300)
    except Exception as exc:  # noqa: BLE001 - no download or no binary for this platform
        pytest.skip(f"the local Temporal dev server is unavailable: {exc}")
    try:
        async with Worker(env.client, task_queue=QUEUE, workflows=[ClaimsReview], activities=[fetch_claim],
                          workflow_runner=UnsandboxedWorkflowRunner()):
            yield env
    finally:
        await env.shutdown()


@pytest.fixture
def bound(temporal, monkeypatch):
    """The adapter talks to the dev server."""
    async def get_client():
        return temporal.client

    monkeypatch.setattr(tclient, "get_client", get_client)
    return temporal


async def _eventually(check, timeout=15.0):
    deadline = time.monotonic() + timeout
    while True:
        value = await check()
        if value or time.monotonic() > deadline:
            return value
        await asyncio.sleep(0.3)


async def _finished(execution_id):
    async def done():
        d = await tex.describe(execution_id, with_result=False)
        return d if d["status"] in tex.TERMINAL else None

    return await _eventually(done)


def _eid():
    return f"exec_{uuid.uuid4().hex[:12]}"


pytestmark_int = pytest.mark.asyncio(loop_scope="module")


@pytestmark_int
async def test_a_started_run_carries_its_search_attributes_and_result(bound):
    eid = _eid()
    started = await tex.start(WF, {"claim_id": "C-1"}, execution_id=eid, task_queue=QUEUE, workspace_id=WS,
                              user_id=7)
    assert started == {"execution_id": eid, "run_id": started["run_id"], "workflow_name": WF,
                       "deployment_name": QUEUE, "status": "RUNNING"} and started["run_id"]
    await _finished(eid)
    d = await tex.describe(eid)
    assert d["status"] == "COMPLETED" and d["workflow_name"] == WF and d["root_execution_id"] == eid
    assert (d["workspace_id"], d["user_id"], d["deployment_name"]) == (WS, "7", QUEUE)
    assert d["result"] == {"fetched": {"claim_id": "C-1", "amount": 120}, "approved": None, "notes": []}
    assert d["start_time"] and d["end_time"] and d["history_length"] > 5
    assert set(d) >= {"execution_id", "status", "start_time", "end_time", "run_id", "parent_execution_id"}
    history = await tex.history_json(eid)
    assert history["events"][0]["eventType"] in ("EVENT_TYPE_WORKFLOW_EXECUTION_STARTED",
                                                 "WorkflowExecutionStarted")
    events = tex.activity_events_from_history(history)
    assert [e["event_type"] for e in events] == ["ACTIVITY_TASK_SCHEDULED", "ACTIVITY_TASK_STARTED",
                                                 "ACTIVITY_TASK_COMPLETED"]
    [step], failure = ex.steps_from_workflow_events(events, WF)
    assert (step.id, step.status, failure) == ("fetch", "COMPLETED", None)
    assert json.loads(step.input_preview) == {"claim_id": "C-1"}
    assert json.loads(step.output_preview) == {"claim_id": "C-1", "amount": 120}
    with pytest.raises(NotFound):
        await tex.describe("exec_does_not_exist")
    with pytest.raises(NotFound):
        await tex.history_json("exec_does_not_exist")


@pytestmark_int
async def test_signal_query_and_update_reach_the_run(bound):
    eid = _eid()
    await tex.start(WF, {"claim_id": "C-2", "wait": True}, execution_id=eid, task_queue=QUEUE, workspace_id=WS)
    await tex.signal(eid, "note", "checked the photos")

    async def noted():
        return (await tex.query(eid, "state"))["notes"] == ["checked the photos"]

    assert await _eventually(noted)
    assert await tex.result(eid) is None  # not terminal yet
    assert await tex.update(eid, "decide", False) == "rejected"
    await _finished(eid)
    assert (await tex.describe(eid))["result"]["approved"] is False
    other = _eid()
    await tex.start(WF, {"claim_id": "C-3", "wait": True}, execution_id=other, task_queue=QUEUE)
    await tex.signal(other, "approve")  # a signal with no payload
    await _finished(other)
    assert (await tex.result(other))["approved"] is True
    with pytest.raises(NotFound):
        await tex.signal("exec_does_not_exist", "approve")


@pytestmark_int
async def test_cancel_terminate_and_batches(bound):
    a, b, c = _eid(), _eid(), _eid()
    for eid in (a, b, c):
        await tex.start(WF, {"claim_id": eid, "wait": True}, execution_id=eid, task_queue=QUEUE, workspace_id=WS)
    await tex.cancel(a)
    assert (await _finished(a))["status"] == "CANCELED"
    assert "error" in (await tex.describe(a))["result"]
    await tex.terminate(b, "operator stopped it")
    assert (await _finished(b))["status"] == "TERMINATED"
    out = await tex.batch_terminate([c, "exec_does_not_exist"], reason="cleanup")
    assert out["succeeded"] == [c] and set(out["failed"]) == {"exec_does_not_exist"}
    assert (await _finished(c))["status"] == "TERMINATED"
    assert (await tex.batch_cancel([]))["succeeded"] == []


@pytestmark_int
async def test_listing_and_metrics_use_the_search_attributes(bound):
    ws = f"ws-{uuid.uuid4().hex[:6]}"
    done, running = _eid(), _eid()
    await tex.start(WF, {"claim_id": "L-1"}, execution_id=done, task_queue=QUEUE, workspace_id=ws, user_id="u1")
    await tex.start(WF, {"claim_id": "L-2", "wait": True}, execution_id=running, task_queue=QUEUE, workspace_id=ws)
    await tex.start(WF, {"claim_id": "L-3"}, execution_id=_eid(), task_queue=QUEUE, workspace_id="ws-elsewhere")
    await _finished(done)

    async def both():
        page = await tex.list_runs(ws)
        return page if len(page["items"]) == 2 else None

    page = await _eventually(both)
    assert page and {r["execution_id"] for r in page["items"]} == {done, running}
    assert page["items"][0]["execution_id"] == running  # the visibility store lists open runs first
    assert (await tex.list_runs(ws, user_id="u1"))["items"][0]["user_id"] == "u1"

    async def completed_only():
        rows = (await tex.list_runs(ws, status="COMPLETED"))["items"]
        return rows if [r["execution_id"] for r in rows] == [done] else None

    assert await _eventually(completed_only)
    first = await tex.list_runs(ws, page_size=1)
    assert len(first["items"]) == 1 and first["next_page_token"]
    second = await tex.list_runs(ws, page_size=1, page_token=first["next_page_token"])
    assert second["items"][0]["execution_id"] != first["items"][0]["execution_id"]
    m = await tex.metrics(ws, WF)
    assert m["counts"]["completed"] == 1 and m["counts"]["running"] == 1 and m["total"] == 2
    assert m["sampled"] == 1 and m["average_duration_seconds"] is not None
    await tex.terminate(running)


@pytestmark_int
async def test_reset_and_pollers_on_the_server(bound):
    eid = _eid()
    await tex.start(WF, {"claim_id": "R-1"}, execution_id=eid, task_queue=QUEUE)
    first = await _finished(eid)
    events = (await tex.history_json(eid))["events"]
    task_done = next(int(e["eventId"]) for e in events
                     if e["eventType"] in ("EVENT_TYPE_WORKFLOW_TASK_COMPLETED", "WorkflowTaskCompleted"))
    out = await tex.reset(eid, task_done, reason="rerun the fetch")
    assert out["execution_id"] == eid and out["run_id"] != first["run_id"]
    assert (await _finished(eid))["run_id"] == out["run_id"]
    pollers = await registry.pollers(QUEUE)
    assert pollers and all(p["identity"] for p in pollers)
    assert await registry.wait_for_poller(QUEUE, since=time.time() - 120, timeout=5)
