"""The planning report (runs.report.build_report): layer timings, decisions and waits, calls."""
from __future__ import annotations

import os
import tempfile
import uuid

from sqlalchemy import create_engine, inspect, text

from app import database
from app.auth import permissions
from app.runs import store
from app.runs.manager import LiveRun
from app.runs.report import build_report

T0 = 1_700_000_000_000


def _ev(event, data, at=None):
    item = {"event": event, "data": data}
    if at is not None:
        item["at"] = T0 + at
    return item


SUMMARY = {"id": "r1", "kind": "workflow_plan", "status": "completed", "created_at": "2026-12-01T10:00:00Z",
           "finished_at": "2026-12-01T10:05:00Z"}

EVENTS = [
    _ev("pipeline", {"layers": [{"name": "understand", "label": "Understand", "stage": True, "children": [
        {"name": "requirement_analysis", "label": "Analyse"}]},
        {"name": "parallel_checks", "label": "Checks", "concurrent": [{"name": "guardrail", "label": "Guard"}]}]}, 0),
    _ev("layer", {"name": "requirement_analysis", "state": "active"}, 100),
    _ev("sublayer", {"parent": "requirement_analysis", "id": "decide", "state": "active", "label": "Decide"}, 150),
    _ev("step", {"kind": "model", "model": "gemini-3.8-flash", "state": "running"}, 160),
    _ev("step", {"kind": "tool", "name": "lookup", "state": "running"}, 170),
    _ev("step", {"kind": "tool", "name": "lookup", "state": "completed"}, 180),
    _ev("sublayer", {"parent": "requirement_analysis", "id": "decide", "state": "completed", "summary": "ok"}, 400),
    _ev("layer", {"name": "requirement_analysis", "state": "completed", "summary": "3 needs"}, 600),
    _ev("decision_required", {"id": "d1", "kind": "approve_plan", "title": "Approve?", "options": ["a", "b"],
                              "default": "a"}, 700),
    _ev("decision_extended", {"id": "d1"}, 800),
    _ev("decision_made", {"id": "d1", "kind": "approve_plan", "by": "user", "choice": "b"}, 10_700),
    _ev("rewind", {"round": 1, "to": "requirement_analysis", "from": "guardrail", "reason": "gap"}, 10_800),
    _ev("layer", {"name": "guardrail", "state": "active"}, 10_900),
    _ev("layer", {"name": "guardrail", "state": "failed", "error": "no model"}, 11_900),
    _ev("error", {"message": "Guardrail could not be decided."}, 12_000),
]


def test_layers_have_times_offsets_and_outcomes():
    r = build_report(SUMMARY, EVENTS)
    assert r["timed"] is True and r["started_at"] == T0 and r["duration_ms"] == 12_000
    by = {l["name"]: l for l in r["layers"]}
    assert by["understand"]["kind"] == "stage"
    assert by["requirement_analysis"]["stage_name"] == "understand"
    assert by["guardrail"]["group"] == "parallel_checks"
    ra = by["requirement_analysis"]
    assert ra["state"] == "completed" and ra["ms"] == 500 and ra["offset_ms"] == 100 and ra["summary"] == "3 needs"
    assert ra["sublayers"][0]["ms"] == 250 and ra["sublayers"][0]["summary"] == "ok"
    assert by["guardrail"]["state"] == "failed" and by["guardrail"]["error"] == "no model"
    assert r["layer_counts"] == {"completed": 1, "failed": 1}


def test_decisions_record_the_wait():
    r = build_report(SUMMARY, EVENTS)
    d = r["decisions"][0]
    assert d["waited_ms"] == 10_000 and d["by"] == "user" and d["choice"] == "b" and d["extended"] == 1
    assert r["waiting_ms"] == 10_000 and r["working_ms"] == 2_000


def test_calls_rewinds_and_errors_are_reported():
    r = build_report(SUMMARY, EVENTS)
    assert {c["kind"]: c["count"] for c in r["calls"]} == {"model": 1, "tool": 1}
    assert r["models"] == [{"model": "gemini-3.8-flash", "count": 1}]
    assert r["rewinds"][0]["to"] == "requirement_analysis" and r["rewinds"][0]["round"] == 1
    assert r["errors"][0]["message"] == "Guardrail could not be decided."


def test_old_runs_without_times_still_report_durations():
    events = [{k: v for k, v in e.items() if k != "at"} for e in EVENTS]
    events.insert(2, {"event": "layer", "data": {"name": "requirement_analysis", "state": "completed", "ms": 480}})
    r = build_report(SUMMARY, events)
    assert r["timed"] is False
    assert r["duration_ms"] == 300_000  # from created_at / finished_at
    assert {l["name"]: l for l in r["layers"]}["requirement_analysis"]["ms"] == 480


def test_live_run_stamps_every_event():
    run = LiveRun(id="r-stamp", kind="agent")
    run.emit("status", {"message": "hi"})
    run.emit("layer", {"name": "x", "state": "active"})
    assert all(isinstance(e["at"], int) and e["at"] > 0 for e in run.events)
    assert [p[3] for p in run._pending] == [e["at"] for e in run.events]


def test_the_report_route_is_open_to_signed_in_users():
    rule = permissions.match("GET", "/runs/abc123/report")
    assert rule is not None and rule.access == permissions.USER and rule.perms == ()


def test_the_store_keeps_times():
    rid = "run-" + uuid.uuid4().hex[:8]
    store.ensure_schema()
    store.create_run(rid, "workflow_plan", "Plan", {"goal": "x"})
    store.write_batch(rid, [[1, "status", {"message": "a"}, T0 + 5], [2, "status", {"message": "b"}]])
    rows = store.events_with_times(rid)
    assert [r["seq"] for r in rows] == [1, 2]
    assert rows[0]["at"] == T0 + 5 and isinstance(rows[1]["at"], int) and rows[1]["at"] > T0
    assert store.events_after(rid, 1) == [{"seq": 2, "event": "status", "data": {"message": "b"}}]


def test_the_store_migrates_old_databases(monkeypatch):
    path = os.path.join(tempfile.mkdtemp(prefix="old_runs_"), "old.db").replace("\\", "/")
    old = create_engine("sqlite:///" + path)
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE pipeline_run_events (id INTEGER PRIMARY KEY, run_id VARCHAR, seq INTEGER, "
                          "event VARCHAR, data JSON)"))
    monkeypatch.setattr(database, "engine", old)
    store.ensure_schema()
    assert "at" in {c["name"] for c in inspect(old).get_columns("pipeline_run_events")}
    store.ensure_schema()  # idempotent
