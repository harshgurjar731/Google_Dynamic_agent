"""The temporalio code the compiler generates is valid, deterministic and behaves as
``services/temporal_workflows_compiler.py`` specifies.

Sample definitions are compiled into a temporary folder, imported, and run on
``WorkflowEnvironment.start_time_skipping()`` with a real ``Worker`` (workflow
sandbox ON, so a non-deterministic import fails the test). ``run_step``,
``open_review``, the connector call and ``flatten_tool_result`` are stubbed through
``sys.modules`` before the generated module is imported.

The first run downloads the Temporal test-server binary.
"""
from __future__ import annotations

import asyncio
import importlib
import sys
import types
import uuid
from typing import Any, Dict, List

import pytest

from app.services.temporal_workflows_compiler import (WorkflowCompileError, _doc, _fn_name, _to_class_name,
                                                      compile_workflow_to_python, step_id_for_activity)
from app.services.workflow_engine.models import StepResult, WorkflowDefinition

temporalio_testing = pytest.importorskip("temporalio.testing")


# --------------------------------------------------------------------------- stubs
class Calls:
    def __init__(self) -> None:
        self.steps: List[str] = []
        self.variables: Dict[str, Dict[str, Any]] = {}
        self.connector: List[Any] = []
        self.fail: Dict[str, int] = {}
        self.review: Dict[str, Any] = {"review_id": "rv1", "sla_seconds": 30, "on_timeout": "fail"}


@pytest.fixture
def stubs(monkeypatch):
    calls = Calls()
    sr = types.ModuleType("app.services.workflow_engine.step_runners")

    async def run_step(step, variables):
        calls.steps.append(step.id)
        calls.variables[step.id] = dict(variables)
        if calls.fail.get(step.id, 0) > 0:
            calls.fail[step.id] -= 1
            return StepResult(step_id=step.id, status="failed", error=f"{step.id} broke")
        if step.type.value == "condition":
            branch = step.config["true_step"] if variables.get("go", True) else step.config["false_step"]
            return StepResult(step_id=step.id, status="completed", output={"condition_result": bool(variables.get("go", True)), "next_step": branch})
        return StepResult(step_id=step.id, status="completed", output={f"{step.id}_value": len(calls.steps)})

    def open_review(step, variables):
        calls.steps.append(step.id)
        return dict(calls.review)

    def resolve_connector_arguments(step, variables):
        return {"q": variables.get("customer")}

    sr.run_step, sr.open_review, sr.resolve_connector_arguments = run_step, open_review, resolve_connector_arguments
    monkeypatch.setitem(sys.modules, sr.__name__, sr)
    # Temporal's sandbox importer can leave the stub as an attribute of the parent package; patch (and so
    # restore) the attribute too, or later `from app.services.workflow_engine import step_runners` gets the stub.
    import app.services.workflow_engine as wf_pkg

    monkeypatch.setattr(wf_pkg, "step_runners", sr, raising=False)
    cs = types.ModuleType("app.services.connector_service")
    cs.flatten_tool_result = lambda r: "\n".join(b.get("text", "") for b in r.get("content", []))
    monkeypatch.setitem(sys.modules, cs.__name__, cs)
    import app.services as services_pkg

    monkeypatch.setattr(services_pkg, "connector_service", cs, raising=False)

    from app.providers import context as pctx
    from app.providers.google import connectors

    async def call_tool(ctx, connector, tool, arguments, credentials_name=None, workspace_id=None):
        calls.connector.append((connector, tool, arguments, credentials_name))
        return {"content": [{"type": "text", "text": f"{tool}:{arguments.get('q')}"}], "isError": False}

    monkeypatch.setattr(connectors, "call_tool", call_tool)
    monkeypatch.setattr(pctx, "current_context", lambda: None)
    return calls


def load(tmp_path, monkeypatch, definition: WorkflowDefinition):
    code = compile_workflow_to_python(definition)
    modname = f"workflow_{definition.name}"
    (tmp_path / f"{modname}.py").write_text(code, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))  # the sandbox re-imports the module by name
    sys.modules.pop(modname, None)
    mod = importlib.import_module(modname)
    workflows = [o for o in vars(mod).values() if hasattr(o, "__temporal_workflow_definition")]
    activities = [o for o in vars(mod).values() if hasattr(o, "__temporal_activity_definition")]
    return code, workflows, activities


def unique(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


async def run_flow(workflows, activities, name, variables, drive=None):
    from temporalio.worker import Worker

    async with await temporalio_testing.WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(env.client, task_queue="tq", workflows=workflows, activities=activities):
            handle = await env.client.start_workflow(name, {"variables": variables}, id="exec_" + uuid.uuid4().hex, task_queue="tq")
            if drive:
                await drive(handle)
            return await handle.result()


async def wait_pending(handle):
    for _ in range(100):
        pending = await handle.query("get_pending_review")
        if pending:
            return pending
        await asyncio.sleep(0.1)
    raise AssertionError("no review became pending")


def full_definition(name: str) -> WorkflowDefinition:
    return WorkflowDefinition(name=name, description="Check a claim", steps=[
        {"id": "intake", "type": "agent", "config": {"agent_id": "ag_1"}, "next_steps": ["route"]},
        {"id": "route", "type": "condition", "config": {"expression": "True", "true_step": "score_a", "false_step": "review"}},
        {"id": "score_a", "type": "tool", "config": {"tool_name": "a"}, "next_steps": ["review"], "parallel_group": "g1"},
        {"id": "score_b", "type": "tool", "config": {"tool_name": "b"}, "next_steps": ["review"], "parallel_group": "g1"},
        {"id": "review", "type": "human_review", "config": {"sla_seconds": 120}, "next_steps": ["lookup"]},
        {"id": "lookup", "type": "connector", "config": {"connector_name": "crm", "tool_name": "find", "credentials_name": "main"}},
    ])


# --------------------------------------------------------------------------- static checks
def test_names_and_literals():
    assert _fn_name("claim-flow", "step 1") == "run_claim_flow_step_1"
    assert step_id_for_activity("run_claim_flow_step_1", "claim-flow", ["step 1"]) == "step 1"
    assert step_id_for_activity("run_claim_flow_score", "claim-flow") == "score"
    assert _to_class_name("insurance_claim_validation") == "InsuranceClaimValidation"
    assert _to_class_name("9lives") == "Workflow9lives"
    assert '"""' not in _doc('a """ b\nc')


def test_hostile_text_cannot_break_module():
    d = WorkflowDefinition(name="hostile", description='end """ \\ \n "quote" — dash', steps=[
        {"id": "s'1", "type": "agent", "description": "x\"\"\"\n# y", "config": {"query_template": "'''\"\"\"\\{{a}}"}}])
    code = compile_workflow_to_python(d)
    compile(code, "x.py", "exec")
    assert code.isascii()


def test_generated_imports_and_structure():
    code = compile_workflow_to_python(full_definition("structure_check"))
    assert "from temporalio import activity, workflow" in code
    assert "from temporalio.common import RetryPolicy" in code
    assert "with workflow.unsafe.imports_passed_through():" in code
    assert "@workflow.defn(name='structure_check', failure_exception_types=[RuntimeError])" in code
    for name in ("review_decision", "user_message", "decide_review", "get_pending_review", "get_progress", "get_last_result", "get_result"):
        assert f"def {name}(" in code
    assert "start_to_close_timeout=timedelta(seconds=30)" in code  # condition
    assert "start_to_close_timeout=timedelta(seconds=60)" in code  # review
    assert "retry_policy=RetryPolicy(maximum_attempts=3)" in code
    assert "asyncio.gather(" in code
    assert "_CONNECTOR_crm__main = {'connector': 'crm', 'credentials_name': 'main'}" in code
    # no wall clock in the workflow
    assert "datetime.now" not in code and "time.time" not in code


def test_empty_definition_compiles():
    code = compile_workflow_to_python(WorkflowDefinition(name="empty_one"))
    compile(code, "x.py", "exec")


def test_compile_error_is_reported(monkeypatch):
    from app.services import temporal_workflows_compiler as c

    monkeypatch.setattr(c, "_workflow_class", lambda d, s: ["def broken(:"])
    with pytest.raises(WorkflowCompileError, match="is not valid Python"):
        c.compile_workflow_to_python(WorkflowDefinition(name="bad"))


# --------------------------------------------------------------------------- behaviour
def test_full_run_with_update_decision(tmp_path, monkeypatch, stubs):
    name = unique("claim")
    _, wfs, acts = load(tmp_path, monkeypatch, full_definition(name))

    async def drive(handle):
        pending = await wait_pending(handle)
        assert pending["step_id"] == "review" and pending["review_id"] == "rv1"
        progress = await handle.query("get_progress")
        assert progress["intake"] == "completed" and progress["review"] == "running"
        res = await handle.execute_update("decide_review", {"decision": "approve", "comment": "fine", "decided_by": "ann", "edits": {"amount": 7}})
        assert res == {"accepted": True, "step_id": "review", "decision": "approve"}

    out = asyncio.run(run_flow(wfs, acts, name, {"customer": "acme"}, drive))
    assert set(out) == {"intake", "route", "score_a", "score_b", "review", "lookup"}
    assert out["review"]["review"]["decision"] == "approve" and out["review"]["amount"] == 7
    assert out["lookup"] == "find:acme"
    assert stubs.connector == [("crm", "find", {"q": "acme"}, "main")]
    # outputs merged into variables for later steps, also as step_<id>_output
    seen = stubs.variables["score_a"]
    assert "intake_value" in seen and "step_intake_output" in seen and seen["customer"] == "acme"


def test_signal_reject_fails_run(tmp_path, monkeypatch, stubs):
    from temporalio.client import WorkflowFailureError

    name = unique("rejecting")
    _, wfs, acts = load(tmp_path, monkeypatch, WorkflowDefinition(name=name, steps=[
        {"id": "check", "type": "human_review", "config": {}, "next_steps": ["after"]},
        {"id": "after", "type": "agent", "config": {}}]))

    async def drive(handle):
        await wait_pending(handle)
        await handle.signal("review_decision", {"step_id": "check", "decision": "reject", "comment": "wrong total"})

    with pytest.raises(WorkflowFailureError) as info:
        asyncio.run(run_flow(wfs, acts, name, {}, drive))
    assert "Human review check: reject" in str(info.value.cause) and "wrong total" in str(info.value.cause)
    assert "after" not in stubs.steps


def test_review_timeout_fails_or_approves(tmp_path, monkeypatch, stubs):
    from temporalio.client import WorkflowFailureError

    name = unique("timeout_fail")
    _, wfs, acts = load(tmp_path, monkeypatch, WorkflowDefinition(name=name, steps=[
        {"id": "wait", "type": "human_review", "config": {"sla_seconds": 60}}]))
    with pytest.raises(WorkflowFailureError) as info:
        asyncio.run(run_flow(wfs, acts, name, {}))
    assert "timed_out" in str(info.value.cause)

    stubs.review = {"review_id": "rv2", "sla_seconds": 60, "on_timeout": "approve"}
    name2 = unique("timeout_ok")
    _, wfs2, acts2 = load(tmp_path, monkeypatch, WorkflowDefinition(name=name2, steps=[
        {"id": "wait", "type": "human_review", "config": {}, "next_steps": ["done"]},
        {"id": "done", "type": "agent", "config": {}}]))
    out = asyncio.run(run_flow(wfs2, acts2, name2, {}))
    assert out["wait"]["review"]["decision"] == "approve" and "done" in out


def test_not_sampled_review_skips_wait(tmp_path, monkeypatch, stubs):
    stubs.review = {"skip": True, "on_timeout": "approve"}
    name = unique("sampled")
    _, wfs, acts = load(tmp_path, monkeypatch, WorkflowDefinition(name=name, steps=[
        {"id": "maybe", "type": "human_review", "config": {"sample_rate": 0.1}}]))
    out = asyncio.run(run_flow(wfs, acts, name, {}))
    assert out["maybe"] == {"review": {"decision": "not_sampled"}}


def test_condition_false_branch(tmp_path, monkeypatch, stubs):
    name = unique("branching")
    _, wfs, acts = load(tmp_path, monkeypatch, WorkflowDefinition(name=name, steps=[
        {"id": "c", "type": "condition", "config": {"true_step": "yes", "false_step": "no"}},
        {"id": "yes", "type": "agent", "config": {}},
        {"id": "no", "type": "agent", "config": {}}]))
    out = asyncio.run(run_flow(wfs, acts, name, {"go": False}))
    assert set(out) == {"c", "no"}


def test_cycle_guard_stops_after_50_steps(tmp_path, monkeypatch, stubs):
    name = unique("looping")
    _, wfs, acts = load(tmp_path, monkeypatch, WorkflowDefinition(name=name, steps=[
        {"id": "a", "type": "agent", "config": {}, "next_steps": ["b"]},
        {"id": "b", "type": "agent", "config": {}, "next_steps": ["a"]}]))
    out = asyncio.run(run_flow(wfs, acts, name, {}))
    assert set(out) == {"a", "b"}
    assert len(stubs.steps) == 50


def test_failed_step_is_retried_then_fails(tmp_path, monkeypatch, stubs):
    from temporalio.client import WorkflowFailureError

    name = unique("retrying")
    _, wfs, acts = load(tmp_path, monkeypatch, WorkflowDefinition(name=name, steps=[{"id": "flaky", "type": "tool", "config": {}}]))
    stubs.fail["flaky"] = 2  # fails twice, the third attempt succeeds
    out = asyncio.run(run_flow(wfs, acts, name, {}))
    assert "flaky" in out and stubs.steps.count("flaky") == 3

    name2 = unique("broken")
    _, wfs2, acts2 = load(tmp_path, monkeypatch, WorkflowDefinition(name=name2, steps=[{"id": "dead", "type": "tool", "config": {}}]))
    stubs.fail["dead"] = 10
    with pytest.raises(WorkflowFailureError):
        asyncio.run(run_flow(wfs2, acts2, name2, {}))
    assert stubs.steps.count("dead") == 3
