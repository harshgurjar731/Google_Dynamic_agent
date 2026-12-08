"""Recurring fixes are proposed as build guidance, never applied on their own (app.learning)."""
from __future__ import annotations

import pytest

from app import database, learning
from app.core.context import PipelineContext
from app.core.events import SSEEvent
from app.core.specs import WorkflowSpec
from app.knowledge import store as knowledge_store


@pytest.fixture
def lessons(monkeypatch):
    learning.BuildLesson.__table__.create(bind=database.engine, checkfirst=True)
    db = database.SessionLocal()
    try:
        db.query(learning.BuildLesson).delete()
        db.commit()
    finally:
        db.close()
    yield


def _revision(code="dataflow.unwired", message="step_3.amount is not wired"):
    return {
        "validation": {"resolved": [{"code": code, "message": message}, {"code": code, "message": message}]},
        "plan": {"items": [
            {"kind": "code", "status": "completed", "title": "Rebuild compute_dscr"},
            {"kind": "code", "status": "failed", "title": "Rebuild other"},
            {"kind": "edit", "status": "completed", "title": "Rename"},
        ]},
    }


def test_signatures_come_from_a_revision():
    sigs = learning.signatures(_revision())
    assert sigs == [("dataflow.unwired", "step_3.amount is not wired"), ("activity.code_fix", "Rebuild compute_dscr")]
    assert learning.signatures({}) == []


def test_a_recurring_fix_is_proposed_once(lessons):
    for i in range(learning.PROPOSE_AFTER + 2):
        assert learning.record_fix(f"wf_{i}", _revision()) == 2
    proposed = knowledge_store.list_items(kind="guidance", status="proposed")
    titles = [p["title"] for p in proposed]
    assert titles.count("Wire every required activity input") == 1
    assert titles.count("Recurring activity code faults") == 1
    item = next(p for p in proposed if p["title"] == "Wire every required activity input")
    assert item["status"] == "proposed" and item["kind"] == "guidance" and item["category"] == "anti_pattern"
    assert "Needed 3 times" in item["body"]
    # Nothing is active: a person approves it on the Knowledge page.
    assert not [p for p in knowledge_store.list_items(kind="guidance", status="active") if p["category"] == "anti_pattern"]


def test_a_fix_below_the_threshold_is_not_proposed(lessons):
    learning.record_fix("wf", _revision(code="input.undeclared", message="{{amount}}"))
    titles = [p["title"] for p in knowledge_store.list_items(kind="guidance")]
    assert "Declare every run input the first step reads" not in titles


def test_benchmark_scoring_reads_a_finished_plan(monkeypatch):
    from app.layers.workflow import data_contract_layer
    from evals import planner_benchmark

    monkeypatch.setattr(data_contract_layer, "check_contract", lambda contract, caps: [])
    ctx = PipelineContext(query="goal")
    ctx.workflow_spec = WorkflowSpec(goal="goal", data_contract={"records": [{"name": "app"}]}, capabilities=[])
    ctx.metadata.update({
        "_workflow_definition": {"steps": [{"id": "a"}, {"id": "b"}, {"id": "c"}]},
        "dry_run": {"passed": True, "rounds": 2, "rolled_back": 0,
                    "scenarios": [{"name": "happy", "passed": True, "problems": []},
                                  {"name": "edge", "passed": False, "problems": ["p1", "p2", "p3", "p4"]}]},
        "_rewind_count": 1,
        "unresolved_postconditions": {"step_topology": ["x"]},
    })
    ctx.events = [SSEEvent("sublayer", {"parent": "verify", "id": "repair_1"}),
                  SSEEvent("sublayer", {"parent": "verify", "id": "repair:2"}),
                  SSEEvent("sublayer", {"parent": "verify", "id": "check"})]
    s = planner_benchmark.score(ctx)
    assert s["contract"] is True and s["valid"] is True and s["dry_run"] is True
    assert s["scenarios"][1] == {"name": "edge", "passed": False, "problems": ["p1", "p2", "p3"]}
    assert s["self_repairs"] == 2 and s["rewinds"] == 1 and s["repairs"] == 1 and s["steps"] == 3
    assert s["unresolved_checks"] == {"step_topology": ["x"]} and s["error"] is None

    ctx.metadata["workflow_validation_failed"] = True
    assert planner_benchmark.score(ctx)["valid"] is False
