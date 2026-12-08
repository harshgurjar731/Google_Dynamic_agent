"""Credentials never reach Cloud Trace or Cloud Logging, and the Logs page never shows sign-in traces.

No Google Cloud calls: spans go to an in-memory exporter, the per-workspace exporter and the Cloud Logging offload
are stubbed, and the Logs page reads canned span and trace payloads instead of Cloud Trace."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.auth import store
from app.auth.context import Principal, use_principal, use_workspace
from app.observability import http as obs_http
from app.observability import tracing
from app.providers import context as pctx
from app.providers.google import trace_reader
from app.providers.google import tracing as gtracing
from app.routes import admin
from app.routes import observability as obs
from tests.test_auth import USER_PW, _err, _key, _user, auth_db  # noqa: F401 - auth_db is a fixture

CTX = SimpleNamespace(project="test-project", fingerprint="fp-test")


@pytest.fixture
def spans(monkeypatch):
    """Tracing switched on, with every finished span kept in memory instead of exported."""
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(tracing._WorkspaceTagger())
    provider.add_span_processor(SimpleSpanProcessor(memory))
    monkeypatch.setattr(tracing, "_provider", provider)
    monkeypatch.setattr(tracing.settings, "OBSERVABILITY_ENABLED", True, raising=False)
    yield memory
    provider.shutdown()


def _call(path, body=b"", query=b"", content_type=b"application/json"):
    """One POST through ``ActionTracingMiddleware``; returns what the app saw."""
    seen = {}

    async def app(scope, receive, send):
        seen["private"] = tracing.is_private()
        seen["body"] = (await receive()).get("body")
        with tracing.span("inner work", "internal") as inner:
            seen["inner_recording"] = inner.is_recording()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        pass

    scope = {"type": "http", "method": "POST", "path": path, "query_string": query,
             "headers": [(b"content-type", content_type), (b"user-agent", b"pytest")]}
    asyncio.run(obs_http.ActionTracingMiddleware(app)(scope, receive, send))
    return seen


# --------------------------------------------------------------------------- scrubbing
def test_scrub_masks_secret_fields_at_any_depth():
    body = {"name": "Claims", "password": "hunter2",
            "config": {"apiKey": "k-1", "client_secret": "s-1", "max_tokens": 50,
                       "steps": [{"Authorization": "Bearer x", "label": "first"}, ("private_key", "token")]},
            "credentials": {"anything": "inside"}}
    out = tracing.scrub(body)
    assert out["name"] == "Claims" and out["password"] == tracing.REDACTED and out["credentials"] == tracing.REDACTED
    assert out["config"]["apiKey"] == tracing.REDACTED and out["config"]["client_secret"] == tracing.REDACTED
    assert out["config"]["max_tokens"] == 50  # "tokens" is not "token"
    assert out["config"]["steps"][0] == {"Authorization": tracing.REDACTED, "label": "first"}
    assert out["config"]["steps"][1] == ["private_key", "token"]  # values are not field names
    assert body["password"] == "hunter2"  # the input is not changed
    for name in ("accessToken", "X-Api-Key", "session_cookie", "passphrase", "db.password"):
        assert tracing.is_secret_field(name.replace("X-", "x_").replace("db.", "")), name
    for name in ("tokenizer", "author", "secretary", "keyword", ""):
        assert not tracing.is_secret_field(name), name


def test_the_private_paths():
    for path in ("/api/auth/login", "/api/auth/password", "/api/admin/auth/login", "/api/admin/users/u1"):
        assert obs_http.is_private_path(path), path
    for path in ("/api/authors", "/api/administrators", "/api/workflows", "/api/vault/secrets", "/health"):
        assert not obs_http.is_private_path(path), path


# --------------------------------------------------------------------------- private requests and spans
def test_sign_in_requests_run_private_and_leave_no_span(spans):
    seen = _call("/api/auth/login", json.dumps({"email": "pat@example.com", "password": "hunter2"}).encode())
    assert seen["private"] is True and seen["inner_recording"] is False
    assert b"hunter2" in seen["body"]  # the app still gets the body, unchanged
    _call("/api/admin/users", b'{"email": "new@example.com"}')
    assert spans.get_finished_spans() == ()


def test_a_traced_action_carries_a_scrubbed_body_and_query(spans):
    body = json.dumps({"name": "Claims", "settings": {"api_key": "k-1", "model": "flash"}}).encode()
    seen = _call("/api/workflows", body, query=b"token=abc&page=2")
    assert seen["private"] is False and seen["inner_recording"] is True
    roots = [s for s in spans.get_finished_spans() if s.name.startswith("POST")]
    [root] = roots
    attrs = dict(root.attributes)
    assert attrs["app.kind"] == "http" and attrs["http.response.status_code"] == 200
    assert json.loads(attrs["app.request.body"]) == {"name": "Claims",
                                                     "settings": {"api_key": tracing.REDACTED, "model": "flash"}}
    assert attrs["url.query"] == "token=%5BREDACTED%5D&page=2"
    assert "k-1" not in json.dumps(attrs) and "abc" not in json.dumps(attrs)


def test_vault_bodies_are_never_captured(spans):
    _call("/api/vault/secrets", json.dumps({"name": "JIRA", "value": "plain-text-secret"}).encode())
    [root] = [s for s in spans.get_finished_spans() if s.name.startswith("POST")]
    assert "app.request.body" not in root.attributes
    assert root.attributes["http.request.body.size"] > 0


def test_a_private_context_opens_no_app_span(spans):
    with tracing.private():
        assert tracing.is_private()
        with tracing.span("load claims", "tool") as s:
            assert s is tracing.INVALID_SPAN and not s.is_recording()
        assert tracing.start_detached("detached", "step") is tracing.INVALID_SPAN
        tracing.event_span("an event")
    assert not tracing.is_private()
    assert spans.get_finished_spans() == ()
    with tracing.span("load claims", "tool"):
        pass
    assert [s.name for s in spans.get_finished_spans()] == ["load claims"]


def test_the_tagger_marks_spans_started_inside_a_private_scope(spans):
    sdk = tracing._provider.get_tracer("some-sdk")  # an SDK's own span, which the app's span() would not skip
    with tracing.private():
        sdk.start_span("sdk call during sign-in").end()
    who = Principal(kind="user", id="u1", email="pat@example.com", workspace_id="ws-1")
    with use_principal(who):
        sdk.start_span("sdk call in a workspace").end()
    private, public = spans.get_finished_spans()
    assert private.attributes[tracing.PRIVATE_ATTRIBUTE] is True
    assert tracing.WORKSPACE_ATTRIBUTE not in private.attributes and "enduser.id" not in private.attributes
    assert public.attributes[tracing.WORKSPACE_ATTRIBUTE] == "ws-1" and public.attributes["enduser.id"] == "user:u1"
    assert tracing.PRIVATE_ATTRIBUTE not in public.attributes


class _Sink:
    def __init__(self):
        self.batches = []

    def export(self, batch):
        self.batches.append(list(batch))
        return SpanExportResult.SUCCESS


def test_the_exporter_drops_private_spans_and_redacts_before_offloading(spans, monkeypatch):
    big_body = json.dumps({"notes": "x" * 2000})
    sdk = tracing._provider.get_tracer("t")
    with tracing.private():
        sdk.start_span("POST /api/auth/login").end()
    with use_workspace("ws-1"):
        s = sdk.start_span("POST /api/workflows")
        s.set_attribute("app.param.api_key", "short-secret")
        s.set_attribute("app.config.client_secret", "s" * 2000)  # big and secret: redacted, never offloaded
        s.set_attribute("app.request.body", big_body)  # big and not secret: offloaded
        s.set_attribute("app.note", "small")
        s.end()
    sink, offloaded, contexts = _Sink(), [], []
    exporter = tracing._WorkspaceRoutingExporter()

    def ctx_for(ws):
        contexts.append(ws)
        return CTX

    monkeypatch.setattr(exporter, "_ctx_for", ctx_for)
    monkeypatch.setattr(exporter, "_exporter", lambda ctx: sink)

    def offload(ctx, trace_hex, span_hex, key, value):
        offloaded.append((key, value))
        return "log:insert-1"

    monkeypatch.setattr(gtracing, "offload_attribute", offload)
    assert exporter.export(spans.get_finished_spans()) == SpanExportResult.SUCCESS
    assert contexts == ["ws-1"]  # the private span formed no group
    [[sent]] = sink.batches
    assert sent.name == "POST /api/workflows"
    assert sent.attributes["app.param.api_key"] == tracing.REDACTED
    assert sent.attributes["app.config.client_secret"] == tracing.REDACTED
    assert sent.attributes["app.request.body"] == "log:insert-1" and sent.attributes["app.note"] == "small"
    assert offloaded == [("app.request.body", big_body)]  # what reaches Cloud Logging is redacted the same way


def test_an_offload_failure_keeps_the_value_and_still_exports(spans, monkeypatch):
    sdk = tracing._provider.get_tracer("t")
    s = sdk.start_span("POST /api/workflows")
    s.set_attribute("app.logs", "line\n" * 400)
    s.end()
    sink = _Sink()
    exporter = tracing._WorkspaceRoutingExporter()
    monkeypatch.setattr(exporter, "_ctx_for", lambda ws: CTX)
    monkeypatch.setattr(exporter, "_exporter", lambda ctx: sink)

    def refuse(*a, **k):
        raise RuntimeError("logging unavailable")

    monkeypatch.setattr(gtracing, "offload_attribute", refuse)
    assert exporter.export(spans.get_finished_spans()) == SpanExportResult.SUCCESS
    assert sink.batches[0][0].attributes["app.logs"].startswith("line\n")


# --------------------------------------------------------------------------- the Logs page
def _summary(trace_id, name, attrs=None, start=1, status="OK"):
    return {"trace_id": trace_id, "name": name, "attributes": attrs or {}, "start_time_ns": start, "status": status,
            "duration_ms": 5, "span_count": 1}


def _span(span_id, name, attrs=None, parent=None, start=1):
    return {"span_id": span_id, "parent_span_id": parent or "0", "name": name, "attributes": attrs or {},
            "start_time_ns": start, "end_time_ns": start + 10, "duration_ms": 1, "status": "OK"}


@pytest.fixture
def reader(monkeypatch):
    """Canned Cloud Trace payloads: ``reader["list"]`` pages and ``reader["traces"]`` by id."""
    canned = {"list": {"items": [], "next_page_token": None}, "traces": {}, "filters": []}

    async def list_traces(ctx, filters=None, page_size=50, page_token=None):
        canned["filters"].append(filters)
        return canned["list"]

    async def get_trace(ctx, trace_id):
        return canned["traces"][trace_id]

    monkeypatch.setattr(trace_reader, "list_traces", list_traces)
    monkeypatch.setattr(trace_reader, "get_trace", get_trace)
    monkeypatch.setattr(pctx, "current_context", lambda: CTX)
    return canned


def test_the_logs_page_hides_sign_in_traces(reader):
    reader["list"]["items"] = [_summary("t1", "POST /api/auth/login"), _summary("t2", "POST /api/admin/users"),
                               _summary("t3", "POST /api/workflows"), _summary("t4", "workflow Claims")]
    page = asyncio.run(obs.traces(kind=None, workflow=None, status=None, q=None, execution_id=None, hours=24,
                                  page_size=50, cursor=None))
    assert [r["trace_id"] for r in page["items"]] == ["t3", "t4"]
    reader["traces"] = {
        "t1": {"trace": _summary("t1", "POST /api/auth/login"), "spans": [_span("a", "POST /api/auth/login")]},
        "t5": {"trace": _summary("t5", "POST /x"), "spans": [_span("b", "POST /x", {tracing.PRIVATE_ATTRIBUTE: "true"})]},
    }
    for trace_id in ("t1", "t5"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(obs.get_trace(trace_id))
        assert exc.value.status_code == 404
    shown = asyncio.run(obs.trace_detail("t5", hide_private=False, ctx=CTX))  # the admin console's own view
    assert shown["root"]["name"] == "POST /x"


def test_the_logs_page_masks_old_request_bodies(reader):
    old_body = json.dumps({"name": "Claims", "auth": {"password": "hunter2"}, "steps": [{"api_key": "k"}]})
    offloaded_body = json.dumps({"connection": {"token": "t-1"}, "query": "select 1"})
    spans = [_span("r", "POST /api/workflows", {"app.request.body": old_body, "app.param.secret": "s-1",
                                                "http.route": "/api/workflows"}),
             _span("c", "chat gemini", {"app.request.body": "log:ins-1", "gen_ai.request.model": "flash"}, "r", 2)]
    trace_reader.merge_offloaded(spans, {"ins-1": {"key": "app.request.body", "value": offloaded_body}})
    reader["traces"]["t1"] = {"trace": _summary("t1", "POST /api/workflows"), "spans": spans}
    detail = asyncio.run(obs.get_trace("t1"))
    root, child = detail["spans"]
    assert json.loads(root["attributes"]["app.request.body"]) == {
        "name": "Claims", "auth": {"password": tracing.REDACTED}, "steps": [{"api_key": tracing.REDACTED}]}
    assert root["attributes"]["app.param.secret"] == tracing.REDACTED
    assert json.loads(child["attributes"]["app.request.body"]) == {"connection": {"token": tracing.REDACTED},
                                                                   "query": "select 1"}
    assert child["parent_span_id"] == "r" and detail["root"]["span_id"] == "r"
    assert "hunter2" not in json.dumps(detail) and "t-1" not in json.dumps(detail)


# --------------------------------------------------------------------------- audit
def test_the_audit_log_has_an_auth_category_and_event_detail(auth_db):
    uid = _user(auth_db, "pat@example.com")
    _user(auth_db, "sam@example.com")
    _err(store.login, "user", "pat@example.com", "wrong guess!!", ip="10.0.0.1")
    _err(store.login, "user", "nobody@example.com", "whatever pw", ip="10.0.0.2")
    ok = store.login("user", "pat@example.com", USER_PW, ip="10.0.0.1")
    store.logout("user", ok["token"])
    auth = store.audit_log(action="auth")["items"]
    assert {e["action"] for e in auth} == {"user_login", "user_logout", "user_invite_accept"}
    assert all("password" not in json.dumps(e["detail"] or {}) or e["detail"] == {"reason": "password"} for e in auth)
    unknown = next(e for e in auth if e["outcome"] == "failed" and e["target_id"] is None)
    assert unknown["actor_email"] == "nobody@example.com" and unknown["detail"] == {"email": "nobody@example.com"}
    pats = store.audit_log(action="auth", actor="PAT@example.com")["items"]
    assert pats and all(e["actor_email"] == "pat@example.com" for e in pats)
    assert store.audit_log(action="user_create")["total"] == 2
    signed_in = next(e for e in auth if e["action"] == "user_login" and e["outcome"] == "ok")
    detail = store.audit_event(signed_in["id"])
    assert detail["ip"] == "10.0.0.1" and detail["workspace_id"] == auth_db["default"]
    assert detail["actor"]["email"] == "pat@example.com" and detail["target"]["id"] == uid
    assert {r["action"] for r in detail["related"]} >= {"user_login", "user_logout", "user_create"}
    assert signed_in["id"] not in {r["id"] for r in detail["related"]}
    assert detail["older_id"] < signed_in["id"] < detail["newer_id"]
    assert _err(store.audit_event, 999999).code == "not_found"


# --------------------------------------------------------------------------- logs and activity
def test_action_search_keeps_root_actions_only(reader):
    reader["list"]["items"] = [
        _summary("t1", "POST /api/workflows", {"enduser.id": "user:u1", "http.status_code": "201"}, 5),
        _summary("t2", "workflow Claims", {"app.kind": "workflow", "enduser.id": "user:u1"}, 4),
        _summary("t3", "chat gemini-3.8-flash", {"gen_ai.operation.name": "chat"}, 3),
        _summary("t4", "POST /api/auth/login", {"enduser.id": "user:u1"}, 2),
        _summary("t5", "run nightly", {}, 1),
        _summary("t6", "execute_tool load_claims", {"app.kind": "tool"}, 1),
    ]
    page = asyncio.run(obs.search_actions("user:u1", None, None, 24, 50, None, ctx=CTX))
    assert [r["trace_id"] for r in page["items"]] == ["t1", "t2", "t5"]
    assert page["items"][0]["actor_ref"] == "user:u1" and page["items"][0]["http_status"] == "201"
    assert reader["filters"][-1]["labels"] == {"enduser.id": "user:u1"} and "name_prefix" not in reader["filters"][-1]
    asyncio.run(obs.search_actions(None, "workflow", None, 24, 50, None, ctx=CTX))
    assert reader["filters"][-1]["name_prefix"] == "workflow " and reader["filters"][-1]["labels"] == {}
    found = asyncio.run(obs.search_actions(None, "http", "WORKFLOWS", 24, 50, None, ctx=CTX))
    assert [r["trace_id"] for r in found["items"]] == ["t1"]


def test_activity_logs_merge_workspaces_and_name_people(auth_db, monkeypatch):
    pat = _user(auth_db, "pat@example.com")
    claims = store.create_workspace("Claims", _key())["id"]
    broken = store.create_workspace("Broken", _key(key_id="k2"))["id"]
    off = store.create_workspace("Off", _key(key_id="k3"))["id"]
    store.update_workspace(off, disabled=True)
    monkeypatch.setattr(tracing, "enabled", lambda: True)
    monkeypatch.setattr(pctx, "context_for_workspace", lambda ws: SimpleNamespace(project=f"p-{ws}"))
    pages = {
        auth_db["default"]: {"items": [{"trace_id": "d1", "name": "POST /api/workflows", "start_time_ns": 10,
                                        "status": "OK", "actor_ref": f"user:{pat}", "http_status": "201"}],
                             "cursor": "next-d"},
        claims: {"items": [{"trace_id": "c1", "name": "workflow Claims", "start_time_ns": 30, "status": "ERROR",
                            "actor_ref": "user:gone"},
                           {"trace_id": "c2", "name": "POST /api/x", "start_time_ns": 20, "status": "OK",
                            "http_status": "500"}],
                 "cursor": None},
    }
    calls = []

    async def search(actor_ref, kind, q, hours, page_size, cursor, ctx=None):
        from app.auth.context import current_workspace_id

        ws = current_workspace_id()
        calls.append((ws, actor_ref, cursor, ctx.project))
        if ws == broken:
            raise HTTPException(status_code=502, detail="Cloud Trace API: permission denied")
        return {**pages[ws], "cursor": None} if cursor else pages[ws]  # the second page is the last

    monkeypatch.setattr(obs, "search_actions", search)

    def logs(**kw):
        args = {"workspace_id": None, "user_id": None, "kind": None, "status": None, "q": None, "hours": 24,
                "page_size": 50, "cursor": None, **kw}
        return asyncio.run(admin.activity_logs(**args))

    out = logs()
    assert [r["trace_id"] for r in out["items"]] == ["c1", "c2", "d1"]  # merged, newest first
    by_id = {r["trace_id"]: r for r in out["items"]}
    assert by_id["d1"]["actor"]["email"] == "pat@example.com" and by_id["d1"]["workspace_name"] == "Default"
    assert by_id["c1"]["actor"] == {"ref": "user:gone", "status": "unknown"} and by_id["c2"]["actor"] is None
    assert by_id["c1"]["read_from"] == claims and by_id["c1"]["workspace_id"] == claims
    errors = {(e["workspace_id"], e["code"]) for e in out["errors"]}
    assert errors == {(off, "no_key"), (broken, "read_failed")}
    assert {c[0] for c in calls} == {auth_db["default"], claims, broken}
    assert {c[3] for c in calls} == {f"p-{auth_db['default']}", f"p-{claims}", f"p-{broken}"}
    assert out["has_more"] and admin._decode_cursor(out["cursor"]) == {auth_db["default"]: "next-d"}
    assert [r["trace_id"] for r in logs(status="error")["items"]] == ["c1", "c2"]
    assert [r["trace_id"] for r in logs(status="ok")["items"]] == ["d1"]
    calls.clear()
    nxt = logs(cursor=out["cursor"], user_id=pat)
    assert calls == [(auth_db["default"], f"user:{pat}", "next-d", f"p-{auth_db['default']}")]
    assert not nxt["has_more"]
    with pytest.raises(HTTPException) as exc:
        logs(cursor="not-a-cursor!")
    assert exc.value.status_code == 422
    monkeypatch.setattr(tracing, "enabled", lambda: False)
    assert logs() == {"enabled": False, "items": [], "cursor": None, "has_more": False, "errors": []}
