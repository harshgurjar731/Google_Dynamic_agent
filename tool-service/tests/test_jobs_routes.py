"""The job API: de-duplication, waiting, recovery and the HTTP surface. A ``JobManager`` with a stub runner is set
through ``jobs.set_manager``; the HTTP tests use a TestClient over ``app.main.app``. Threading events with timeouts
hold a job "running" for as long as a test needs."""
from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.models import SynthesisJob
from app.synthesis import jobs
from app.synthesis.jobs import JobManager
from tests.samples import GST_SPEC, gst_spec


class StubRunner:
    """Blocks until ``release`` is set, then answers ``result``; records the specs it was given."""

    def __init__(self, result=None):
        self.release = threading.Event()
        self.started = threading.Event()
        self.specs = []
        self.result = result or {"status": "approved", "tool_name": "apply_gst", "purpose": "activity",
                                 "message": "Built, verified and approved", "tool_id": 7, "version": 1}

    def __call__(self, spec, session_factory, emit=None, job_id=None):
        self.specs.append(spec)
        self.started.set()
        emit("layer", "Validate the specification", {"layer": "intake"})
        self.release.wait(10)
        emit("verified", "verified on attempt 1")
        return dict(self.result, tool_name=spec.name)


@pytest.fixture
def manager(clean_db):
    runner = StubRunner()
    mgr = JobManager(SessionLocal, runner=runner, workers=2)
    jobs.set_manager(mgr)
    yield mgr, runner
    runner.release.set()
    mgr.shutdown()
    jobs.set_manager(None)


def test_identical_in_flight_requests_share_a_job(manager):
    mgr, runner = manager
    first, joined = mgr.submit(gst_spec())
    again, joined_again = mgr.submit(gst_spec())
    other, _ = mgr.submit(gst_spec(description="Apply GST at the reduced rate and return the tax and grand total."))
    assert not joined and joined_again and again == first and other != first
    runner.release.set()
    done = mgr.wait(first, 5)
    assert done["done"] and done["status"] == "approved" and done["result"]["tool_id"] == 7
    stages = [e["stage"] for e in done["events"]]
    assert stages[0] == "queued" and stages[-1] == "done" and "verified" in stages
    fresh, joined_fresh = mgr.submit(gst_spec())  # finished: a new request starts a new job
    assert fresh != first and not joined_fresh


def test_wait_times_out_while_the_job_is_running(manager):
    mgr, runner = manager
    job_id, _ = mgr.submit(gst_spec())
    assert runner.started.wait(5)
    view = mgr.wait(job_id, 0.2)
    assert view["status"] == "running" and not view["done"]
    events, done = mgr.events(job_id, since=1)
    assert not done and all(e["seq"] > 1 for e in events)


def test_recover_marks_orphans_interrupted(manager, clean_db):
    mgr, _ = manager
    for jid, status in (("orphan-1", "running"), ("orphan-2", "queued"), ("finished", "failed")):
        clean_db.add(SynthesisJob(id=jid, spec_hash=jid, name="apply_gst", status=status))
    clean_db.commit()
    assert mgr.recover() == 2
    view = mgr.get("orphan-1")
    assert view["status"] == "interrupted" and view["done"]
    assert "service restarted" in view["result"]["message"] and mgr.get("finished")["status"] == "failed"
    assert mgr.get("no-such-job") is None


def _sse(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_the_http_job_api(manager):
    from app.main import app

    mgr, runner = manager
    body = {**GST_SPEC, "feedback": {"runtime_error": "KeyError: 'subtotal'", "failing_input": {"subtotal": "1,250"}}}
    with TestClient(app) as http:
        sent = http.post("/synthesis/jobs", json=body)
        assert sent.status_code == 202
        job = sent.json()
        assert job["status"] in ("queued", "running") and job["tool_name"] == "apply_gst" and not job["joined_existing"]
        assert http.post("/synthesis/jobs", json=body).json()["job_id"] == job["job_id"]  # de-duplicated
        assert runner.started.wait(5)
        assert runner.specs[0].feedback["failing_input"] == {"subtotal": "1,250"}  # kept through the HTTP schema
        running = http.get(f"/synthesis/jobs/{job['job_id']}").json()
        assert running["state"] == "running" and running["result"] is None
        runner.release.set()
        mgr.wait(job["job_id"], 5)
        status = http.get(f"/synthesis/jobs/{job['job_id']}").json()
        assert status["state"] == "done" and status["status"] == "approved" and status["result"]["tool_id"] == 7
        stream = http.get(f"/synthesis/jobs/{job['job_id']}/events")
        assert stream.headers["content-type"].startswith("text/event-stream")
        events = _sse(stream.text)
        assert events[0][0] == "progress" and events[-1] == ("result", status["result"])
        later = _sse(http.get(f"/synthesis/jobs/{job['job_id']}/events", params={"since": 3}).text)
        assert all(data["seq"] > 3 for kind, data in later if kind == "progress")
        assert http.get("/synthesis/jobs/missing").status_code == 404
        assert http.get("/synthesis/jobs/missing/events").status_code == 404


def test_the_legacy_synthesize_endpoint(manager, monkeypatch):
    from app.config import settings
    from app.main import app

    mgr, runner = manager
    monkeypatch.setattr(settings, "SYNTHESIZE_WAIT_SECONDS", 0.3)
    with TestClient(app) as http:
        slow = http.post("/synthesize", json=GST_SPEC)
        assert slow.status_code == 202 and slow.json()["status"] == "running"
        assert slow.json()["message"].startswith("Still building — poll /synthesis/jobs/")
        runner.release.set()
        mgr.wait(slow.json()["job_id"], 5)
        monkeypatch.setattr(settings, "SYNTHESIZE_WAIT_SECONDS", 5)
        done = http.post("/synthesize", json={**GST_SPEC, "description": GST_SPEC["description"] + " Again."})
        assert done.status_code == 200
        out = done.json()
        assert out["status"] == "approved" and out["version"] == "1" and out["tool_id"] == 7 and out["job_id"]
