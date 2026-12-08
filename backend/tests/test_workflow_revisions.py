"""Revising a saved workflow: edit operations, the semantic diff, suggestions, the revision pipeline, applying with
conflict detection, versions and undo, and fix plans. Decisions are stubbed; edits chosen in the UI are given as
operations directly. The workflow store is in memory and revisions live in a temporary SQLite database."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database
from app.core import decision
from app.services import workflow_revision_service as service
from app.services.workflow_engine.models import WorkflowDefinition
from app.workflow_revisions import operations as ops
from app.workflow_revisions.diff import diff_definitions
from app.workflow_revisions.suggestions import suggestions_for


def run(coro):
    return asyncio.run(coro)


def _definition():
    return {
        "name": "loan", "description": "Check a loan", "entry_step": "fetch",
        "input_schema": [{"name": "customer_id", "type": "string", "required": True}],
        "steps": [
            {"id": "fetch", "type": "tool", "next_steps": ["score"],
             "config": {"tool_name": "fetch_customer", "arguments": {"customer_id": "{{customer_id}}"}}},
            {"id": "score", "type": "agent", "next_steps": ["check"],
             "config": {"agent_id": "a1", "query_template": "Score {{step_fetch_output}}"}},
            {"id": "check", "type": "condition", "next_steps": [],
             "config": {"expression": "{{step_score_output.score}} > 50", "true_step": "approve",
                        "false_step": "reject"}},
            {"id": "approve", "type": "agent", "next_steps": [],
             "config": {"agent_id": "a2", "query_template": "Approve {{step_score_output}}"}},
            {"id": "reject", "type": "agent", "next_steps": [],
             "config": {"agent_id": "a3", "query_template": "Explain {{step_score_output}}"}},
        ]}


def _apply(*operations, definition=None):
    return ops.apply_operations(definition or _definition(), list(operations))


def _steps(result):
    return {s["id"]: s for s in result.definition["steps"]}


# --------------------------------------------------------------------------- operations
def test_removing_a_middle_step_reconnects_and_flags_a_dangling_template():
    res = _apply({"op": "remove_step", "step_id": "score"})
    steps = _steps(res)
    assert "score" not in steps and steps["fetch"]["next_steps"] == ["check"]
    assert any("'check' still reads step_score_output" in w for w in res.warnings)
    assert any("'approve' still reads step_score_output" in w for w in res.warnings)


def test_removing_the_entry_step_moves_the_entry_to_its_successor():
    res = _apply({"op": "remove_step", "step_id": "fetch"})
    assert res.definition["entry_step"] == "score"


def test_add_after_splices_into_the_flow_and_add_before_the_entry_becomes_the_entry():
    res = _apply({"op": "add_step", "after": "fetch",
                  "step": {"id": "validate", "type": "transform", "config": {"transform_code": "output = 1"}}},
                 {"op": "add_step", "before": "fetch", "step": {"id": "intro", "type": "agent"}})
    steps = _steps(res)
    assert steps["fetch"]["next_steps"] == ["validate"] and steps["validate"]["next_steps"] == ["score"]
    assert res.definition["entry_step"] == "intro" and steps["intro"]["next_steps"] == ["fetch"]


def test_adding_on_a_condition_branch():
    res = _apply({"op": "add_step", "after": "check", "branch": "false", "step": {"id": "log", "type": "tool"}})
    steps = _steps(res)
    assert steps["check"]["config"]["false_step"] == "log" and steps["log"]["next_steps"] == ["reject"]
    assert steps["check"]["config"]["true_step"] == "approve"
    bad = _apply({"op": "add_step", "after": "fetch", "branch": "true", "step": {"id": "x", "type": "tool"}})
    assert bad.failed and "is not a condition" in bad.failed[0]["note"] and "x" not in _steps(bad)


def test_rename_updates_links_and_templates():
    res = _apply({"op": "rename_step", "step_id": "score", "new_id": "rate"})
    steps = _steps(res)
    assert steps["fetch"]["next_steps"] == ["rate"] and steps["rate"]["next_steps"] == ["check"]
    assert steps["check"]["config"]["expression"] == "{{step_rate_output.score}} > 50"
    assert steps["approve"]["config"]["query_template"] == "Approve {{step_rate_output}}"
    assert res.warnings == []
    taken = _apply({"op": "rename_step", "step_id": "score", "new_id": "fetch"})
    assert taken.failed and "already exists" in taken.failed[0]["note"]


def test_move_detaches_and_reattaches():
    res = _apply({"op": "move_step", "step_id": "fetch", "after": "score"})
    steps = _steps(res)
    assert res.definition["entry_step"] == "score"
    assert steps["score"]["next_steps"] == ["fetch"] and steps["fetch"]["next_steps"] == ["check"]


def test_a_parallel_group_converges_and_the_predecessor_targets_the_first_member():
    res = _apply({"op": "add_step", "after": "fetch", "step": {"id": "credit", "type": "tool"}},
                 {"op": "set_parallel_group", "step_ids": ["score", "credit"], "group": "assess"})
    steps = _steps(res)
    assert steps["fetch"]["next_steps"] == ["score"]
    assert steps["score"]["next_steps"] == steps["credit"]["next_steps"] == ["check"]
    assert steps["score"]["parallel_group"] == steps["credit"]["parallel_group"] == "assess"
    dissolved = ops.apply_operations(res.definition, [{"op": "remove_step", "step_id": "credit"}])
    assert "parallel_group" not in _steps(dissolved)["score"]  # one member left: the group dissolves
    assert _steps(dissolved)["fetch"]["next_steps"] == ["score"]


def test_a_failed_operation_is_reported_and_leaves_no_trace():
    res = _apply({"op": "update_step", "step_id": "score", "changes": {"description": "Score the customer"}},
                 {"op": "add_step", "after": "nowhere", "step": {"id": "ghost", "type": "agent"}},
                 {"op": "rename_step", "step_id": "nope", "new_id": "y"},
                 {"op": "explode"}, {"op": "remove_step"})
    assert [o["ok"] for o in res.outcomes] == [True, False, False, False, False]
    assert res.failed[0]["note"] == "There is no step 'nowhere'."
    assert res.failed[2]["note"] == "Unknown operation 'explode'." and res.failed[3]["note"] == "remove_step needs step_id."
    expected = _definition()
    expected["steps"][1]["description"] = "Score the customer"
    assert res.definition == expected  # the half-added ghost step was rolled back


def test_update_step_merges_config_and_null_deletes_a_key():
    res = _apply({"op": "update_step", "step_id": "score",
                  "changes": {"config": {"model": "gemini-2.5-flash", "agent_id": None}, "tier": "smart"}})
    score = _steps(res)["score"]
    assert score["config"] == {"query_template": "Score {{step_fetch_output}}", "model": "gemini-2.5-flash"}
    assert score["tier"] == "smart"
    whole = _apply({"op": "update_step", "step_id": "score",
                    "changes": {"config": {"agent_id": "a9"}, "replace_config": True}})
    assert _steps(whole)["score"]["config"] == {"agent_id": "a9"}


def test_inputs_can_be_added_and_removed():
    res = _apply({"op": "upsert_input", "input": {"name": "amount", "type": "number"}},
                 {"op": "upsert_input", "input": {"name": "customer_id", "description": "CRM id"}},
                 {"op": "remove_input", "name": "nope"})
    assert res.definition["input_schema"] == [
        {"name": "customer_id", "type": "string", "required": True, "description": "CRM id"},
        {"name": "amount", "type": "number"}]
    assert res.failed[0]["note"] == "There is no input 'nope'."
    gone = ops.apply_operations(res.definition, [{"op": "remove_input", "name": "amount"}])
    assert [f["name"] for f in gone.definition["input_schema"]] == ["customer_id"]


# --------------------------------------------------------------------------- diff and suggestions
def test_the_diff_reports_steps_edges_and_the_entry():
    after = _apply({"op": "rename_step", "step_id": "fetch", "new_id": "load"}).definition
    d = diff_definitions(_definition(), after)
    assert d["changed"] and d["steps_added"] == ["load"] and d["steps_removed"] == ["fetch"]
    assert ["load", "score"] in d["edges_added"] and ["fetch", "score"] in d["edges_removed"]
    assert d["entry_step"] == {"before": "fetch", "after": "load"}
    changed = _apply({"op": "update_step", "step_id": "score", "changes": {"config": {"agent_id": "a7"}}}).definition
    mod = diff_definitions(_definition(), changed)["steps_modified"]
    assert mod == [{"step_id": "score", "changes": [{"field": "config.agent_id", "before": "a1", "after": "a7"}]}]
    same = diff_definitions(_definition(), WorkflowDefinition(**_definition()))
    assert not same["changed"] and same["stats"] == {"added": 0, "removed": 0, "modified": 0, "edges": 0,
                                                     "inputs": 0}


def test_suggestions_put_errors_first_and_fall_back_to_improvements():
    issues = [{"severity": "warning", "code": "step.unreachable", "step_id": "x", "message": "x is unreachable"},
              {"severity": "error", "code": "agent.missing_binding", "step_id": "score", "message": "No agent"},
              {"severity": "error", "code": "mystery", "step_id": None, "message": "Something broke"}]
    out = suggestions_for(issues)
    assert [s["severity"] for s in out] == ["error", "error", "warning"]
    assert out[0]["prompt"].startswith("Bind step 'score' to an existing agent")
    assert out[1]["prompt"] == "Fix this: Something broke"
    assert out[2]["prompt"] == "Connect step 'x' into the flow, or remove it if it is not needed."
    improvements = suggestions_for([])
    assert len(improvements) == 4 and all(s["kind"] == "improve" for s in improvements)


# --------------------------------------------------------------------------- the service
class _Queue:
    def __init__(self):
        self.events = []

    def put_nowait(self, event):
        self.events.append(event)

    def named(self, name):
        return [e.data for e in self.events if e.event == name]


@pytest.fixture
def env(monkeypatch):
    """A private revisions database, an in-memory workflow store, no rule or catalogue calls, scripted decisions."""
    from app.layers.revision import context_layer
    from app.rules import store as rules_store
    from app.services import code_rebuild
    from app.services.workflow_engine import engine, rule_validation
    from app.workflow_revisions import fix_plan

    __import__("app.workflow_revisions.models")
    path = os.path.join(tempfile.mkdtemp(prefix="revisions_"), "r.db").replace("\\", "/")
    db = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    database.Base.metadata.create_all(bind=db)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(autocommit=False, autoflush=False, bind=db))

    workflows = {}

    def get_workflow(name):
        data = workflows.get(name)
        return WorkflowDefinition.model_validate(copy.deepcopy(data)) if data else None

    def save_workflow(definition):
        workflows[definition.name] = definition.model_dump(mode="json", exclude={"created_at", "updated_at",
                                                                                "has_unpublished_changes"})
        return definition.name

    async def no_catalog():
        return {}

    async def no_inventory(client):
        return {}, {}

    async def catalog(ctx):
        return {"activities": [{"name": "fetch_customer"}], "agents": [], "connectors": "(none available)"}

    async def no_knowledge(self, ctx, name):
        return None

    state = {"answers": {}, "calls": [], "diagnosis": {}, "rebuild": None, "rebuilds": []}

    async def decide(client, model, system, user, phase="decision", **kw):
        state["calls"].append(phase)
        answer = state["answers"].get(phase, {})
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer)

    async def diagnose(name, base=None, execution_id=None):
        return state["diagnosis"]

    async def rebuild(tool_id, error=None, comment=None, failing_input=None, expected_output=None,
                      update_workflows=True, on_event=None):
        state["rebuilds"].append({"tool_id": tool_id, "error": error, "comment": comment, "input": failing_input,
                                  "update_workflows": update_workflows})
        if isinstance(state["rebuild"], Exception):
            raise state["rebuild"]
        return state["rebuild"]

    monkeypatch.setattr(engine, "get_workflow", get_workflow)
    monkeypatch.setattr(engine, "save_workflow", save_workflow)
    monkeypatch.setattr(rule_validation, "_activity_catalog", no_catalog)
    monkeypatch.setattr(rule_validation, "_inventory", no_inventory)
    monkeypatch.setattr(rules_store, "effective_rules", lambda *a, **k: [])
    monkeypatch.setattr(context_layer, "_catalog", catalog)
    monkeypatch.setattr(context_layer.RevisionContextLayer, "_load_knowledge", no_knowledge)
    monkeypatch.setattr(decision, "decide", decide)
    monkeypatch.setattr(fix_plan, "diagnose", diagnose)
    monkeypatch.setattr(code_rebuild, "rebuild_from_failure", rebuild)
    monkeypatch.setattr("app.learning.record_fix", lambda *a, **k: 0)
    save_workflow(WorkflowDefinition(**_definition()))
    state["workflows"] = workflows
    yield state
    db.dispose()


def _hash():
    return service.ensure_workflow("loan").semantic_hash()


EDIT = [{"op": "update_step", "step_id": "score", "changes": {"description": "Score the customer"}}]


def test_a_direct_edit_is_proposed_without_changing_the_workflow(env):
    before = _hash()
    queue = _Queue()
    rev = run(service.propose(None, "loan", operations=EDIT, event_queue=queue))
    assert rev["status"] == "proposed" and rev["operations"] == EDIT and env["calls"] == []  # no model call
    assert rev["instruction"] == "Change step 'score'" and rev["base_hash"] == before
    assert rev["diff"]["steps_modified"][0]["step_id"] == "score"
    assert rev["proposed_definition"]["steps"][1]["description"] == "Score the customer"
    assert _hash() == before
    assert queue.named("revision_proposed") == [{"id": rev["id"], "status": "proposed"}]
    assert [t["name"] for t in rev["trace"]][-1] == "revision_proposal"


def test_apply_saves_versions_and_undo_restores(env):
    original = _hash()
    rev = run(service.propose(None, "loan", operations=EDIT))
    out = service.apply("loan", rev["id"])
    assert out["version_no"] == 2 and out["revision"]["status"] == "applied"
    assert service.ensure_workflow("loan").steps[1].description == "Score the customer"
    versions = service.list_versions("loan")
    assert [v["version_no"] for v in versions["versions"]] == [2, 1] and versions["can_undo"]
    assert [v["is_current"] for v in versions["versions"]] == [True, False]
    with pytest.raises(service.RevisionConflict, match="already been applied"):
        service.apply("loan", rev["id"])
    service.undo("loan")
    assert _hash() == original


def test_apply_is_refused_when_the_workflow_changed_since(env):
    rev = run(service.propose(None, "loan", operations=EDIT))
    changed = service.ensure_workflow("loan")
    changed.description = "Edited elsewhere"
    env["workflows"]["loan"] = changed.model_dump(mode="json", exclude={"has_unpublished_changes"})
    with pytest.raises(service.RevisionConflict, match="has changed since this was proposed"):
        service.apply("loan", rev["id"])
    assert service.get_revision("loan", rev["id"])["status"] == "superseded"
    assert service.ensure_workflow("loan").description == "Edited elsewhere"


def test_apply_with_errors_needs_explicit_consent(env):
    unbind = [{"op": "update_step", "step_id": "score", "changes": {"config": {"agent_id": None,
                                                                              "query_template": None}}}]
    rev = run(service.propose(None, "loan", operations=unbind))
    assert rev["status"] == "proposed" and rev["validation"]["error_count"] >= 1
    with pytest.raises(service.RevisionInvalid, match="would leave"):
        service.apply("loan", rev["id"])
    assert service.apply("loan", rev["id"], allow_errors=True)["valid"] is False


def test_a_no_op_edit_fails_instead_of_proposing_nothing(env):
    rev = run(service.propose(None, "loan", operations=[{"op": "update_workflow", "description": "Check a loan"}]))
    assert rev["status"] == "failed" and "would not change the workflow" in rev["error"]
    assert rev["proposed_definition"] is None
    with pytest.raises(service.RevisionInvalid):
        run(service.propose(None, "loan"))
    with pytest.raises(service.RevisionNotFound):
        run(service.propose(None, "ghost", operations=EDIT))


def test_server_owned_fields_survive_apply(env):
    published = service.ensure_workflow("loan")
    published.is_deployed, published.id = True, "wf-1"
    published.published_hash = published.semantic_hash()
    env["workflows"]["loan"] = published.model_dump(mode="json", exclude={"has_unpublished_changes"})
    rev = run(service.propose(None, "loan", operations=EDIT))
    service.apply("loan", rev["id"])
    saved = service.ensure_workflow("loan")
    assert saved.is_deployed and saved.id == "wf-1" and saved.published_hash == published.published_hash
    assert saved.has_unpublished_changes  # a revision never makes a workflow look published


def test_an_instruction_becomes_operations_and_a_proposal(env):
    env["answers"]["revision_intent"] = {
        "operations": [{"op": "rename_step", "step_id": "score", "new_id": "rate"}, {"op": "bogus"}],
        "summary": "Rename the scoring step", "reasoning": "The user calls it rating."}
    rev = run(service.propose(object(), "loan", "Call the scoring step 'rate'"))
    assert env["calls"] == ["revision_intent"]
    assert rev["status"] == "proposed" and rev["summary"] == "Rename the scoring step"
    assert rev["operations"] == [{"op": "rename_step", "step_id": "score", "new_id": "rate"}]  # malformed dropped
    assert rev["diff"]["steps_added"] == ["rate"] and rev["reasoning"] == "The user calls it rating."
    assert [i["id"] for i in rev["plan"]["items"]] == ["op0", "validate", "propose"]
    assert all(i["status"] == "completed" for i in rev["plan"]["items"])


def test_an_ambiguous_instruction_asks_instead_of_guessing(env):
    env["answers"]["revision_intent"] = {"understood": False, "question": "Which step should be faster?"}
    rev = run(service.propose(object(), "loan", "Make it faster"))
    assert rev["status"] == "needs_clarification" and rev["clarification"] == "Which step should be faster?"
    assert rev["proposed_definition"] is None and rev["diff"] == {}
    env["answers"]["revision_intent"] = {"operations": []}
    assert run(service.propose(object(), "loan", "Hmm"))["clarification"].startswith("I could not tell what")


def test_a_model_failure_is_recorded_not_raised(env):
    env["answers"]["revision_intent"] = RuntimeError("model down")
    rev = run(service.propose(object(), "loan", "Add a review step"))
    assert rev["status"] == "failed" and "the model did not answer" in rev["error"]
    assert service.list_revisions("loan")[0]["id"] == rev["id"]


# --------------------------------------------------------------------------- fix plans
DIAGNOSIS = {"execution_id": "run-9", "status": "FAILED", "error": "KeyError: 'id'",
             "failed_steps": [{"step_id": "fetch", "step_type": "tool", "tool_name": "fetch_customer",
                               "tool_id": 7, "error": "KeyError: 'id'", "input_preview": '{"customer_id": "c1"}'}]}
CODE_FIX = {"code_fixes": [{"tool_name": "fetch_customer", "change": "Read customer_id, not id",
                            "problem": "KeyError on id"}, {"tool_name": "not_in_workflow", "change": "x"}],
            "summary": "Fix the fetch activity"}


def test_a_failed_run_is_planned_and_the_activity_code_is_rebuilt(env):
    env["diagnosis"] = DIAGNOSIS
    env["answers"]["revision_intent"] = CODE_FIX
    env["rebuild"] = {"status": "approved", "version": 3, "tool_id": 7}
    queue = _Queue()
    rev = run(service.propose(object(), "loan", "Fix the failed run", execution_id="run-9", event_queue=queue))
    assert env["rebuilds"] == [{"tool_id": 7, "error": "KeyError: 'id'",
                                "comment": "Read customer_id, not id\n\nWhy: KeyError on id",
                                "input": {"customer_id": "c1"}, "update_workflows": False}]
    assert rev["status"] == "proposed"
    fetch = rev["proposed_definition"]["steps"][0]
    assert fetch["config"]["tool_version"] == 3  # pinned on the proposal only
    assert service.ensure_workflow("loan").steps[0].config.get("tool_version") is None
    assert rev["plan"]["code_fixes"] == [{"tool_name": "fetch_customer", "version": 3, "tool_id": 7,
                                          "created": True}]
    items = {i["id"]: i for i in rev["plan"]["items"]}
    assert set(items) == {"code0", "validate", "propose"} and items["code0"]["status"] == "completed"
    assert "v3 built and tested" in items["code0"]["note"]
    assert queue.named("fix_plan")[0]["diagnosis"]["execution_id"] == "run-9"


def test_a_code_fix_that_does_not_build_fails_the_turn_when_nothing_else_changes(env):
    from app.services import code_rebuild

    env["diagnosis"] = DIAGNOSIS
    env["answers"]["revision_intent"] = CODE_FIX
    env["rebuild"] = code_rebuild.RebuildError("The activity has no stored specification.")
    rev = run(service.propose(object(), "loan", "Fix the failed run"))
    assert rev["status"] == "failed"
    assert rev["error"] == ("The activity code could not be fixed: fetch_customer: The activity has no stored "
                            "specification.")
    items = {i["id"]: i for i in rev["plan"]["items"]}
    assert items["code0"]["status"] == "failed" and items["propose"]["status"] == "failed"
