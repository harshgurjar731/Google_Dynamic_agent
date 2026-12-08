"""Queues, background tasks, run history and orphan recovery. No network."""
from __future__ import annotations

import asyncio
import gc
import os
import tempfile
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.auth.context import use_workspace
from app.core import runtime


def run(coro):
    return asyncio.run(coro)


def _temp_engine(prefix):
    path = os.path.join(tempfile.mkdtemp(prefix=prefix), "db.sqlite").replace("\\", "/")
    return create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})


# --------------------------------------------------------------------------- runtime
def test_the_thread_count_is_sized_for_io(monkeypatch):
    monkeypatch.delenv("WORKER_THREADS", raising=False)
    assert 32 <= runtime.thread_count() <= 256
    monkeypatch.setenv("WORKER_THREADS", "12")
    assert runtime.thread_count() == 12
    monkeypatch.setenv("WORKER_THREADS", "100000")
    assert runtime.thread_count() == 512
    monkeypatch.setenv("WORKER_THREADS", "lots")
    assert runtime.thread_count() >= 32


def test_spawned_tasks_are_held_until_done():
    async def main():
        release = asyncio.Event()
        finished = []

        async def work():
            await release.wait()
            finished.append(True)

        task = runtime.spawn(work(), name="held")
        del task
        gc.collect()  # create_task keeps only a weak reference; spawn keeps a strong one
        await asyncio.sleep(0)
        held = [t for t in runtime.background_tasks() if t.get_name() == "held"]
        assert len(held) == 1
        release.set()
        await asyncio.sleep(0.01)
        assert finished == [True]
        assert not [t for t in runtime.background_tasks() if t.get_name() == "held"]

    run(main())


def test_drain_cancels_what_does_not_finish_in_time():
    async def main():
        task = runtime.spawn(asyncio.sleep(30), name="slow")
        await runtime.drain(timeout=0.05)
        assert task.cancelled()

    run(main())


def test_per_key_gates_are_fifo_and_separate_per_key():
    async def main():
        a = runtime.key_gate("calls", 1, key_id="ws-a")
        assert runtime.key_gate("calls", 1, key_id="ws-a") is a
        b = runtime.key_gate("calls", 1, key_id="ws-b")
        assert b is not a
        assert runtime.key_gate("calls", 2, key_id="ws-a") is not a  # a new limit is a new gate

        gate = runtime.key_gate("fifo", 1, key_id="k")
        order = []

        async def worker(n):
            async with gate:
                order.append(n)
                await asyncio.sleep(0.01)

        await gate.acquire()
        tasks = [asyncio.create_task(worker(n)) for n in range(5)]
        await asyncio.sleep(0.01)
        other = runtime.key_gate("fifo", 1, key_id="other")
        assert not other.locked()  # another key is never held up by this one
        gate.release()
        await asyncio.gather(*tasks)
        assert order == [0, 1, 2, 3, 4]

    run(main())


# --------------------------------------------------------------------------- the run manager
class _Store:
    INTERRUPTED_MESSAGE = "The server restarted while this was running."

    def __init__(self):
        self.created, self.batches = [], []

    def create_run(self, run_id, kind, title, request):
        self.created.append(run_id)

    def write_batch(self, run_id, events, fields=None):
        self.batches.append((run_id, list(events), dict(fields or {})))

    def get_run(self, run_id):
        return None


@pytest.fixture
def manager(monkeypatch):
    from app.config import settings
    from app.runs import manager as m

    monkeypatch.setattr(m, "store", _Store())
    monkeypatch.setattr(settings, "RUN_CONCURRENCY", 1)
    return m


def _statuses(run):
    return [e["data"]["message"] for e in run.events if e["event"] == "status"]


def test_runs_beyond_the_limit_wait_in_line_and_say_so(manager):
    async def main():
        mgr = manager.RunManager()
        release = asyncio.Event()

        async def slow(live):
            await release.wait()
            return manager.RunOutcome(result="done")

        async def quick(live):
            return manager.RunOutcome(result=live.id)

        first = await mgr.start("test", "first", {}, slow)
        await asyncio.sleep(0.05)
        second = await mgr.start("test", "second", {}, quick)
        third = await mgr.start("test", "third", {}, quick)
        await asyncio.sleep(0.1)
        r1, r2, r3 = (mgr.live(x["id"]) for x in (first, second, third))
        assert "Starting" in _statuses(r1)
        assert _statuses(r2) == ["Waiting for a free slot — you're next"]
        assert _statuses(r3) == ["Waiting for a free slot — 1 ahead of you"]
        assert not r2.finished and not r3.finished

        release.set()
        await asyncio.wait_for(asyncio.gather(r1.task, r2.task, r3.task), 5)
        assert [r.status for r in (r1, r2, r3)] == ["completed", "completed", "completed"]
        assert _statuses(r3)[-1] == "Starting"
        assert r2.result == r2.id
        assert r1.events[-1]["event"] == "run_end"
        assert any(fields.get("status") == "completed" for _id, _ev, fields in manager.store.batches)

    run(main())


def test_cancelling_a_waiting_run_frees_its_place(manager):
    async def main():
        mgr = manager.RunManager()
        release = asyncio.Event()

        async def slow(live):
            await release.wait()
            return manager.RunOutcome()

        async def quick(live):
            return manager.RunOutcome()

        first = await mgr.start("test", "first", {}, slow)
        await asyncio.sleep(0.05)
        waiting = await mgr.start("test", "waiting", {}, quick)
        behind = await mgr.start("test", "behind", {}, quick)
        await asyncio.sleep(0.1)
        assert mgr.cancel(waiting["id"]) is True
        w = mgr.live(waiting["id"])
        await asyncio.gather(w.task, return_exceptions=True)
        assert w.status == "cancelled" and w.error == "Stopped before it finished."
        assert waiting["id"] not in mgr._waiting.get("default", [])
        await asyncio.sleep(0.7)
        assert "Waiting for a free slot — you're next" in _statuses(mgr.live(behind["id"]))
        assert mgr.cancel(waiting["id"]) is False  # already finished

        release.set()
        b = mgr.live(behind["id"])
        await asyncio.wait_for(b.task, 5)
        assert b.status == "completed"

    run(main())


def test_shutdown_interrupts_live_runs(manager):
    async def main():
        mgr = manager.RunManager()

        async def forever(live):
            await asyncio.sleep(30)

        started = await mgr.start("test", "long", {}, forever)
        await asyncio.sleep(0.05)
        await mgr.shutdown()
        live = mgr.live(started["id"])
        assert live.status == "interrupted" and live.error == _Store.INTERRUPTED_MESSAGE

    run(main())


# --------------------------------------------------------------------------- history and recovery
@pytest.fixture
def history_db(monkeypatch):
    """A temporary database for local executions, reviews and background runs."""
    from app.runs import models as _runs  # noqa: F401
    from app.services.workflow_engine import reviews as _reviews  # noqa: F401
    from app.services.workflow_engine import run_history

    engine = _temp_engine("history_")
    database.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(run_history, "SessionLocal", Session)
    monkeypatch.setattr(database, "SessionLocal", Session)
    yield Session
    engine.dispose()


def _wf_run(eid, status):
    from app.services.workflow_engine.models import WorkflowRun, WorkflowStatus

    return WorkflowRun(execution_id=eid, workflow_name="loans", status=WorkflowStatus(status),
                       start_time=datetime.now(timezone.utc), variables={"x": 1}, result={"partial": True})


def _review(Session, eid):
    from app.services.workflow_engine.reviews import HumanReview

    with Session() as s:
        s.add(HumanReview(execution_id=eid, step_id="approve", engine="local", status="pending"))
        s.commit()


def _review_status(Session, eid):
    from app.services.workflow_engine.reviews import HumanReview

    with Session() as s:
        return s.query(HumanReview).filter(HumanReview.execution_id == eid).one().status


def test_history_survives_and_a_restart_closes_orphans(history_db):
    from app.services.workflow_engine import run_history

    with use_workspace(None):
        run_history.save(_wf_run("e-done", "COMPLETED"))
        run_history.save(_wf_run("e-open", "RUNNING"))
        _review(history_db, "e-open")
        assert run_history.load("e-done").status.value == "COMPLETED"
        assert {r.execution_id for r in run_history.recent("loans")} == {"e-done", "e-open"}

        closed = run_history.interrupt_orphans()
        assert closed == {"executions": 1, "reviews": 1}
        reopened = run_history.load("e-open")
        assert reopened.status.value == "TERMINATED"
        assert reopened.result == {"partial": True, "error": run_history._RESTART_ERROR, "interrupted": True}
        assert run_history.load("e-done").status.value == "COMPLETED"
        assert _review_status(history_db, "e-open") == "timed_out"
        assert run_history.interrupt_orphans() == {"executions": 0, "reviews": 0}


def test_shutdown_closes_live_runs(history_db):
    from app.services.workflow_engine import run_history

    with use_workspace(None):
        live = [_wf_run("e-live", "RUNNING"), _wf_run("e-finished", "COMPLETED")]
        _review(history_db, "e-live")
        assert run_history.interrupt_live(live) == {"executions": 1, "reviews": 1}
        closed = run_history.load("e-live")
        assert closed.status.value == "TERMINATED" and "shut down" in closed.result["error"]
        assert run_history.load("e-finished") is None  # a finished run is not touched


def test_an_unfinished_plan_reclaims_only_what_nothing_uses(monkeypatch):
    from app.core.context import PipelineContext
    from app.layers.workflow import plan_control
    from app.services.workflow_engine import engine as wf_engine

    engine = _temp_engine("wfdefs_")
    wf_engine._WorkflowRecord.__table__.create(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with Session() as s:
        s.add(wf_engine._WorkflowRecord(name="other_flow", definition_json='{"steps": [{"agent_id": "A-used"}]}'))
        s.commit()
    monkeypatch.setattr(wf_engine, "_Session", Session)
    removed = []

    async def remove(ctx, item):
        removed.append(item["ref"])

    monkeypatch.setattr(plan_control, "_remove", remove)
    ctx = PipelineContext(query="g", client=object())
    plan_control.record_created(ctx, "agent", "A-used", "Used agent")
    plan_control.record_created(ctx, "agent", "A-spare", "Spare agent")
    ctx.error = "The plan stopped."
    report = run(plan_control.reclaim_unused(ctx, "unfinished"))
    assert removed == ["A-spare"]
    assert report["removed"] == 1 and report["left"] == 1
    assert ctx.error == "The plan stopped."  # reclaiming is housekeeping
    assert plan_control.ROLLED_BACK_KEY not in ctx.metadata

    # A plan that saved its workflow keeps everything.
    saved = PipelineContext(query="g", client=object())
    plan_control.record_created(saved, "agent", "A-x", "x")
    plan_control.record_created(saved, "workflow", "wf", "wf")
    assert run(plan_control.reclaim_unused(saved))["removed"] == 0
    engine.dispose()


def test_restart_recovery_reads_the_event_log(history_db, monkeypatch):
    from app.layers.workflow import plan_control
    from app.runs import models, recovery, store

    seen = []

    async def reclaim(ctx, reason=""):
        seen.append([i["ref"] for i in plan_control.created(ctx)])
        return {"removed": 1, "left": 1, "items": [{"ref": "A-spare", "removed": True}]}

    monkeypatch.setattr(plan_control, "reclaim_unused", reclaim)
    import app.dependencies as deps

    monkeypatch.setattr(deps, "get_ai_client", lambda *a, **k: SimpleNamespace())
    with use_workspace(None):
        store.create_run("plan-1", "workflow_plan", "Plan", {})
        store.write_batch("plan-1", [
            [1, "plan_item_created", {"kind": "agent", "ref": "A-used", "name": "Used"}],
            [2, "plan_item_created", {"kind": "agent", "ref": "A-spare", "name": "Spare"}],
            [3, "plan_item_created", {"kind": "library", "ref": "L-1", "name": "Docs"}],
            [4, "plan_rolled_back", {"items": [{"kind": "library", "ref": "L-1", "removed": True}]}],
        ])
        store.create_run("chat-1", "agent_chat", "Chat", {})
        assert store.mark_interrupted() == 2

        totals = run(recovery.reclaim_interrupted_plans())
        assert totals == {"runs": 1, "removed": 1, "left": 1}
        assert seen == [["A-used", "A-spare"]]  # the rolled-back library is not reclaimed again
        with history_db() as s:
            row = s.get(models.PipelineRunRecord, "plan-1")
            assert row.status == "interrupted" and row.result["reclaimed"]["removed"] == 1
        # The outcome is stored, so reclaiming happens once.
        assert run(recovery.reclaim_interrupted_plans()) == {"runs": 0, "removed": 0, "left": 0}
