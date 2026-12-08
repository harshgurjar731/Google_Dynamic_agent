"""Goal agents (a bounded re-plan loop), and guidance feedback from build outcomes."""
from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.services.workflow_engine import step_runners
from app.services.workflow_engine.models import StepResult, WorkflowStep


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- goal loop
@pytest.fixture
def agent(monkeypatch):
    """Scripted agent answers and goal verdicts; records every agent call."""
    state = {"answers": [], "verdicts": [], "calls": [], "judged": []}

    async def run_agent_step(step, variables):
        state["calls"].append({"template": step.config.get("query_template"), "variables": dict(variables)})
        answer = state["answers"].pop(0)
        return StepResult(step_id=step.id, status="completed", output=answer, output_preview=str(answer)[:40])

    async def decide_json(client, model, system, user):
        state["judged"].append(user)
        verdict = state["verdicts"].pop(0)
        if isinstance(verdict, Exception):
            raise verdict
        return verdict

    monkeypatch.setattr(step_runners, "run_agent_step", run_agent_step)
    monkeypatch.setattr(step_runners, "_decide_json", decide_json)
    import app.dependencies as deps

    monkeypatch.setattr(deps, "get_ai_client", lambda *a, **k: object())
    return state


def _goal_step(iterations=None, primary="goal"):
    archetype = {"primary_type": primary, "criteria": ["Every invoice is matched"]}
    if iterations is not None:
        archetype["goal_iterations"] = iterations
    return WorkflowStep(id="matcher", type="agent",
                        config={"agent_id": "a1", "query_template": "Match {{invoices}}", "archetype": archetype})


def test_the_goal_loop_replans_from_what_remains_until_done(agent):
    agent["answers"] += [{"matched": 3}, {"matched": 5}]
    agent["verdicts"] += [{"done": False, "reason": "two left", "remaining": "invoices 4 and 5"},
                          {"done": True, "reason": "all matched"}]
    result = run(step_runners.run_agent_or_goal_step(_goal_step(), {"invoices": "1-5"}))

    assert len(agent["calls"]) == 2
    first, second = agent["calls"]
    assert first["template"] == "Match {{invoices}}"
    assert "PROGRESS SO FAR (your previous attempt):\n{{__goal_progress}}" in second["template"]
    assert "WHAT REMAINS:\n{{__goal_remaining}}" in second["template"]
    assert second["variables"]["__goal_remaining"] == "invoices 4 and 5"
    assert '"matched": 3' in second["variables"]["__goal_progress"]
    assert "- Every invoice is matched" in agent["judged"][0]
    assert "REQUEST:\nMatch 1-5" in agent["judged"][0]

    assert result.output == {"matched": 5, "_goal": {"iterations": 2, "budget": 3, "done": True,
                                                     "reason": "all matched", "remaining": ""}}
    assert result.output_preview.startswith("[goal met after 2 of 3 iteration(s)]")


def test_the_goal_loop_stops_at_its_budget(agent):
    agent["answers"] += ["a", "b"]
    agent["verdicts"] += [{"done": False, "reason": "not yet"}, {"done": False, "reason": "still not"}]
    result = run(step_runners.run_goal_step(_goal_step(iterations=2), {"invoices": "x"}))
    assert len(agent["calls"]) == 2
    assert result.output == "b"
    assert result.output_preview.startswith("[goal not met after 2 of 2 iteration(s)]")
    # When the judge gives no 'remaining', its reason is what is left.
    assert agent["calls"][1]["variables"]["__goal_remaining"] == "not yet"


def test_the_budget_is_clamped(agent, monkeypatch):
    agent["answers"] += ["x"] * 6
    agent["verdicts"] += [{"done": False}] * 6
    result = run(step_runners.run_goal_step(_goal_step(iterations=50), {}))
    assert len(agent["calls"]) == 6 and "after 6 of 6" in result.output_preview


def test_a_judge_failure_stops_the_loop_as_done(agent):
    agent["answers"] += [{"r": 1}]
    agent["verdicts"] += [RuntimeError("judge down")]
    result = run(step_runners.run_goal_step(_goal_step(), {}))
    assert len(agent["calls"]) == 1
    assert result.output["_goal"]["done"] is True
    assert "goal check unavailable" in result.output["_goal"]["reason"]


def test_non_goal_agents_run_once(agent):
    agent["answers"] += ["only answer"]
    result = run(step_runners.run_agent_or_goal_step(_goal_step(primary="reactive"), {}))
    assert len(agent["calls"]) == 1 and agent["judged"] == []
    assert result.output == "only answer" and not result.output_preview.startswith("[goal")


def test_the_goal_judge_awaits_the_decision(monkeypatch):
    """_decide_json awaits core.decision.decide (it used to call it synchronously and always failed)."""
    from app.core import decision

    async def decide(client, model=None, system="", user="", **kw):
        return '{"done": true, "reason": "ok"}'

    monkeypatch.setattr(decision, "decide", decide)
    assert run(step_runners._decide_json(object(), "m", "s", "u")) == {"done": True, "reason": "ok"}


# --------------------------------------------------------------------------- guidance feedback
@pytest.fixture
def kdb(monkeypatch):
    """A temporary knowledge and process database."""
    for module in ("app.catalog.models", "app.knowledge.models", "app.process.models"):
        __import__(module)
    path = os.path.join(tempfile.mkdtemp(prefix="kdb_"), "k.db").replace("\\", "/")
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=engine))
    yield engine
    engine.dispose()


def _guidance(title):
    from app.knowledge import store

    return store.create_item({"kind": "guidance", "category": "best_practice", "title": title,
                              "body": f"{title}: always do it this way.", "strength": "should"})


def test_repeated_rollbacks_send_guidance_back_to_review(kdb):
    from app.knowledge import store

    item = _guidance("Split screening from scoring")
    for _ in range(store.UNHELPFUL_ROLLBACKS - 1):
        assert store.record_outcome([item["id"]], accepted=False) == []
    assert store.get_item(item["id"])["status"] == "active"
    assert store.record_outcome([item["id"]], accepted=False) == [item["id"]]
    flagged = store.get_item(item["id"])
    assert flagged["status"] == "proposed"
    assert f"{store.UNHELPFUL_ROLLBACKS} builds that used it were rolled back" in flagged["rationale"]


def test_guidance_that_also_helped_is_not_flagged(kdb):
    from app.knowledge import store

    item = _guidance("Use one run input")
    for _ in range(store.UNHELPFUL_ROLLBACKS + 1):
        store.record_outcome([item["id"]], accepted=True)
    for _ in range(store.UNHELPFUL_ROLLBACKS):
        assert store.record_outcome([item["id"]], accepted=False) == []
    assert store.get_item(item["id"])["status"] == "active"


def _planned_ctx(item, rolled_back):
    from app.core.context import PipelineContext
    from app.core.specs import WorkflowSpec
    from app.knowledge import pipeline as kp
    from app.layers.workflow import plan_control

    ctx = PipelineContext(query="g", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="g", workflow_name="invoice_flow", provisioned_agents={})
    ctx.metadata[kp.CONTEXT_KEY] = {"enabled": True, "items": [item],
                                    "refs": {"G1": {"id": item["id"], "title": item["title"]}}}
    kp.record_refs(ctx, "goal_decomposition", {"guidance_refs": ["[G1]"]})
    if rolled_back:
        ctx.metadata[plan_control.ROLLED_BACK_KEY] = True
    return ctx


def test_a_rolled_back_workflow_counts_against_its_guidance(kdb):
    from app.knowledge import store
    from app.layers.knowledge_context_layer import KnowledgeContextLayer

    item = _guidance("Check the VAT")
    layer = KnowledgeContextLayer(pipeline="workflow")
    for _ in range(store.UNHELPFUL_ROLLBACKS):
        ctx = _planned_ctx(item, rolled_back=True)
        layer._persist(ctx)
    stats = store.get_item(item["id"])["stats"]
    assert stats["rolled_back_builds"] == store.UNHELPFUL_ROLLBACKS and stats["accepted_builds"] == 0
    assert stats["used"] == 0  # a rolled-back plan records no usage
    assert store.get_item(item["id"])["status"] == "proposed"
    assert [e.data for e in ctx.events if e.event == "guidance_flagged"] == [{"ids": [item["id"]]}]

    kept = _guidance("Match within tolerance")
    ctx = _planned_ctx(kept, rolled_back=False)
    layer._persist(ctx)
    stats = store.get_item(kept["id"])["stats"]
    assert stats["accepted_builds"] == 1 and stats["used"] == 1 and stats["rolled_back_builds"] == 0


def test_the_feedback_route_lists_the_guidance_that_was_used(kdb):
    from fastapi.testclient import TestClient

    from app.knowledge import store
    from app.main import app

    unused = _guidance("Never used")
    good = _guidance("Used and accepted")
    bad = _guidance("Rolled back")
    store.bump_stats([good["id"]], "used")
    store.bump_stats([good["id"]], "used")
    store.record_outcome([bad["id"]], accepted=False)

    body = TestClient(app).get("/api/knowledge/feedback").json()
    assert body["rollback_threshold"] == store.UNHELPFUL_ROLLBACKS
    assert body["count"] == 2
    # Rolled-back guidance first, then by use.
    assert [i["id"] for i in body["items"]] == [bad["id"], good["id"]]
    assert unused["id"] not in [i["id"] for i in body["items"]]
