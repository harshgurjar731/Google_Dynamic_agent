"""A run's question counts down; with no answer the recommended choice is taken (runs.manager.LiveRun)."""
from __future__ import annotations

import asyncio

from app.runs.manager import LiveRun


def _run(coro):
    return asyncio.run(coro)


def _events(run: LiveRun, name: str):
    return [e["data"] for e in run.events if e["event"] == name]


def test_no_answer_takes_the_recommended_choice():
    async def go():
        run = LiveRun(id="r-timeout", kind="workflow_plan")
        answer = await run.ask("approve_plan", {"title": "Approve?"}, ["accept", "revise"], "accept", timeout=0.2)
        return run, answer

    run, answer = _run(go())
    assert answer == {"by": "timeout", "choice": "accept"}
    asked = _events(run, "decision_required")[0]
    assert asked["recommended"] == "accept" and asked["options"] == ["accept", "revise"]
    made = _events(run, "decision_made")[0]
    assert made["by"] == "timeout" and made["choice"] == "accept"
    assert run.pending_decisions() == []


def test_keep_waiting_moves_the_deadline_and_an_answer_still_wins():
    async def go():
        run = LiveRun(id="r-extend", kind="workflow_plan")
        task = asyncio.create_task(run.ask("approve_plan", {"title": "Approve?"}, ["accept", "revise"], "accept",
                                           timeout=0.5))
        while not run.pending_decisions():
            await asyncio.sleep(0.01)
        decision_id = run.pending_decisions()[0]
        first_deadline = _events(run, "decision_required")[0]["deadline"]
        extended = run.extend(decision_id, 30)
        await asyncio.sleep(0.7)  # past the original deadline
        assert not task.done()
        run.answer(decision_id, "revise", {"message": "split step 2"})
        return run, await task, first_deadline, extended

    run, answer, first_deadline, extended = _run(go())
    assert extended["deadline"] > first_deadline
    assert _events(run, "decision_extended")
    assert answer["by"] == "user" and answer["choice"] == "revise"
    assert answer["data"] == {"message": "split step 2"}


def test_an_answer_outside_the_options_is_refused():
    async def go():
        run = LiveRun(id="r-bad", kind="workflow_plan")
        task = asyncio.create_task(run.ask("k", {}, ["a", "b"], "a", timeout=5))
        while not run.pending_decisions():
            await asyncio.sleep(0.01)
        did = run.pending_decisions()[0]
        try:
            run.answer(did, "c")
            raised = False
        except ValueError:
            raised = True
        run.answer(did, "b")
        return raised, await task

    raised, answer = _run(go())
    assert raised and answer["choice"] == "b"
