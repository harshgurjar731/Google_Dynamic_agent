"""ActivityGapLayer (tool_gap_layer): retries failed activity builds, defers what can be rebuilt, hands unspecifiable
activities to an agent; and a saved workflow's activity step can be rebuilt on demand (workflow_engine.activity_rebuild).
The code generation and the Tool Service are mocked; no model is called."""
from __future__ import annotations

import asyncio

import pytest

import app.layers.codegen as codegen
from app.config import settings
from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, CodeRequirement, CodeResolution, WorkflowSpec
from app.layers.workflow import tool_gap_layer as tg
from app.services.workflow_engine import activity_rebuild
from app.services.workflow_engine.models import WorkflowDefinition, WorkflowStep


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _req(name):
    return CodeRequirement(name=name, purpose="activity",
                           input_schema={"type": "object", "properties": {"x": {"type": "number"}}},
                           output_schema={"type": "object", "properties": {"y": {"type": "number"}}})


def built(name):
    return CodeResolution(status="built", name=name, version=1, tool_id=f"t-{name}", created=True,
                          requirement=_req(name), output_schema={"type": "object"})


def failed(message="the build failed", retry=None, status="failed"):
    return CodeResolution(status=status, message=message, retry_requirement=retry)


@pytest.fixture
def resolve(monkeypatch):
    """Scripts `codegen.resolve_code_needs`: one list of resolutions per call; records the capability ids."""
    script = []
    calls = []

    async def resolve_code_needs(needs, client=None, on_event=None, concurrency=3, code_check=None):
        calls.append([n.capability["id"] for n in needs])
        out = script.pop(0)
        return [out[n.capability["id"]] for n in needs]

    monkeypatch.setattr(codegen, "resolve_code_needs", resolve_code_needs)
    monkeypatch.setattr(settings, "WORKFLOW_BUILD_AUTO_ATTEMPTS", 3, raising=False)
    return script, calls


class AutoAsk:
    """An event queue whose user always takes the recommended answer."""

    def __init__(self):
        self.asked = []
        self.events = []

    def put_nowait(self, event):
        self.events.append(event)

    async def ask(self, kind, payload, options, default):
        self.asked.append((kind, default, payload.get("attempts")))
        return {"choice": default}


def _ctx(ask=False):
    ctx = PipelineContext(query="Assess loans", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Assess loans", workflow_name="loans", capabilities=[
        CapabilitySpec(id="ratio", name="Debt ratio", purpose="Compute the debt ratio", kind="activity"),
        CapabilitySpec(id="band", name="Risk band", purpose="Assign the risk band", kind="activity"),
        CapabilitySpec(id="letter", name="Letter", purpose="Write to the applicant", kind="agent",
                       depends_on=["ratio", "band"]),
    ])
    if ask:
        ctx.event_queue = AutoAsk()
    return ctx


def _issues(ctx, code):
    return [i for i in ctx.metadata.get("build_issues") or [] if i["code"] == code]


# --------------------------------------------------------------------------- the layer
def test_a_failed_build_is_retried_once_on_its_own(resolve):
    script, calls = resolve
    script += [{"ratio": built("debt_ratio"), "band": failed()}, {"band": built("risk_band")}]
    ctx = _ctx()
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert calls == [["ratio", "band"], ["band"]]
    assert ctx.metadata["activity_bindings"] == {"ratio": "debt_ratio", "band": "risk_band"}
    assert ctx.metadata["activity_requirements"]["band"]["name"] == "risk_band"
    names = [a["name"] for a in ctx.workflow_spec.inventory["activities"]]
    assert names == ["debt_ratio", "risk_band"]


def test_an_activity_the_safety_screen_refused_is_never_rebuilt_or_handed_to_an_agent(resolve):
    script, calls = resolve
    script += [{"ratio": built("debt_ratio"), "band": failed("Blocked by tool safety rule", status="blocked")}]
    ctx = _ctx(ask=True)
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert calls == [["ratio", "band"]]  # no retry
    band = next(c for c in ctx.workflow_spec.capabilities if c.id == "band")
    assert band.kind == "activity"  # not handed to an agent
    assert ctx.event_queue.asked == [("build_failed", "manual", 1)]
    assert "band" not in ctx.metadata["activity_bindings"]
    assert _issues(ctx, "activity.unbuilt")[0]["step_id"] == "band"


def test_a_build_failure_with_a_sound_spec_is_deferred_to_the_first_run(resolve):
    script, calls = resolve
    checked = _req("risk_band")
    script += [{"ratio": built("debt_ratio"), "band": failed("smoke test failed", retry=checked)},
               {"band": failed("smoke test failed again")}]  # the retry loses the spec: it is kept
    ctx = _ctx()
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert calls == [["ratio", "band"], ["band"]]
    assert ctx.metadata["activity_bindings"]["band"] == "risk_band"
    assert ctx.metadata["activity_requirements"]["band"]["name"] == "risk_band"
    deferred = _issues(ctx, "activity.deferred")
    assert deferred and deferred[0]["severity"] == "warning" and "on the first run" in deferred[0]["message"]
    assert _issues(ctx, "activity.unbuilt") == []


def test_an_activity_that_cannot_be_specified_is_done_by_an_agent(resolve):
    script, calls = resolve
    script += [{"ratio": built("debt_ratio"), "band": failed("The specification could not be made implementable")},
               {"band": failed("still not implementable")},
               {"band": failed("still not implementable")}]
    ctx = _ctx(ask=True)
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert calls == [["ratio", "band"], ["band"], ["band"]]
    # Asked after the automatic retry (recommend retry), then after the limit (recommend an agent).
    assert [(d, a) for _, d, a in ctx.event_queue.asked] == [("retry", 2), ("agent", 3)]
    band = next(c for c in ctx.workflow_spec.capabilities if c.id == "band")
    assert band.kind == "agent"
    assert tg.AGENT_HANDOVER_NOTE in band.purpose
    assert "could not be built" in band.mode_rationale
    # Nothing is left unbound: no unbuilt error, no binding for an activity that no longer exists.
    assert _issues(ctx, "activity.unbuilt") == [] and "band" not in ctx.metadata["activity_bindings"]
    assert ctx.layer_summary("activity_gap") == "0 reused, 1 built, 0 failed, 1 handed to an agent."


def test_with_nothing_to_build_the_layer_passes_through(resolve):
    script, calls = resolve
    ctx = PipelineContext(query="g", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="g", capabilities=[CapabilitySpec(id="a", kind="agent")])
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert calls == []
    plan = [e for e in ctx.events if e.event == "activity_plan"][0]
    assert "no activities to build" in plan.data["note"]


# --------------------------------------------------------------------------- rebuild on demand
def _definition(config=None, step_type="tool"):
    return WorkflowDefinition(name="loans", description="Assess loans", steps=[
        WorkflowStep(id="ratio", type=step_type, description="Compute the debt ratio",
                     config=config if config is not None else {"tool_name": "debt_ratio", "tool_version": 1,
                                                               "arguments": {"income": "{{income}}"}}),
        WorkflowStep(id="letter", type="agent", config={"query_template": "Ratio {{step_ratio_output.ratio}} and "
                                                                          "{{ step_ratio_output.band }}"}),
    ])


@pytest.fixture
def rebuild(monkeypatch):
    needs = []
    outcome = {"res": built("debt_ratio")}

    async def resolve_code_need(need, **kw):
        needs.append(need)
        return outcome["res"]

    monkeypatch.setattr(codegen, "resolve_code_need", resolve_code_need)
    return needs, outcome


def test_a_rebuild_uses_the_stored_requirement_and_rebinds_the_step(rebuild):
    needs, outcome = rebuild
    res = built("debt_ratio")
    res.version = 4
    outcome["res"] = res
    definition = _definition({"tool_name": "debt_ratio", "tool_version": 1,
                              "code_requirement": _req("debt_ratio").as_request()})
    resolution, rebound = run(activity_rebuild.rebuild_step_activity(definition, "ratio"))
    assert rebound and resolution.status == "built"
    need = needs[0]
    assert need.origin == "runtime" and need.requirement.name == "debt_ratio"
    cfg = definition.steps[0].config
    assert cfg["tool_version"] == 4 and cfg["code_requirement"]["name"] == "debt_ratio"


def test_without_a_requirement_a_rebuild_authors_one_from_the_workflow(rebuild):
    needs, outcome = rebuild
    res = built("debt_ratio_v2")
    res.version = None
    outcome["res"] = res
    definition = _definition()
    _, rebound = run(activity_rebuild.rebuild_step_activity(definition, "ratio"))
    need = needs[0]
    assert need.origin == "workflow" and need.requirement is None
    assert need.capability["outputs"] == ["ratio", "band"]
    assert need.capability["inputs"] == ["income"]
    assert need.goal == "Assess loans" and need.intent == "Compute the debt ratio"
    cfg = definition.steps[0].config
    assert rebound and cfg["tool_name"] == "debt_ratio_v2" and "tool_version" not in cfg


def test_a_failed_rebuild_leaves_the_step_alone(rebuild):
    _, outcome = rebuild
    outcome["res"] = failed("nope")
    definition = _definition()
    resolution, rebound = run(activity_rebuild.rebuild_step_activity(definition, "ratio"))
    assert not rebound and resolution.status == "failed"
    assert definition.steps[0].config["tool_version"] == 1


def test_a_rebuild_rejects_a_non_activity_step(rebuild):
    with pytest.raises(activity_rebuild.RebuildError, match="agent step, not an activity step"):
        run(activity_rebuild.rebuild_step_activity(_definition(), "letter"))
    with pytest.raises(activity_rebuild.RebuildError, match="not in workflow"):
        run(activity_rebuild.rebuild_step_activity(_definition(), "missing"))
