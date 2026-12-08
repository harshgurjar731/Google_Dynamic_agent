"""Activities are authored in dependency order ("waves"), each seeing what the activities before it return.

Reproduces a recorded failure: every activity was specified at once, so `application_completeness_check` returned
`equipment_cost` while `affordability_calculation` expected `equipment_cost_gbp`.
"""
from __future__ import annotations

import asyncio

from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, CodeNeed, CodeRequirement, CodeResolution, WorkflowSpec
from app.layers.codegen.profiles import _renamed_upstream_fields
from app.layers.workflow import tool_gap_layer as tg

COMPLETENESS_OUT = {"type": "object", "properties": {"equipment_cost": {"type": "number"},
                                                     "annual_turnover": {"type": "number"},
                                                     "complete": {"type": "boolean"}}}


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _caps():
    return [
        CapabilitySpec(id="intake", name="Take the application", purpose="Read it", kind="agent"),
        CapabilitySpec(id="completeness", name="Completeness check", purpose="Check completeness", kind="activity",
                       depends_on=["intake"], outputs=["equipment_cost"]),
        CapabilitySpec(id="review", name="Underwriter notes", purpose="Note concerns", kind="agent",
                       depends_on=["completeness"]),
        CapabilitySpec(id="afford", name="Affordability", purpose="Compute affordability", kind="activity",
                       depends_on=["review"], inputs=["equipment_cost"]),
        CapabilitySpec(id="letter", name="Decision letter", purpose="Write the letter", kind="activity",
                       depends_on=["afford", "completeness"]),
    ]


# --------------------------------------------------------------------------- waves
def test_waves_follow_dependencies_through_agent_steps():
    waves = tg.activity_waves(_caps(), ["completeness", "afford", "letter"])
    # `afford` depends on `completeness` through the agent step `review`.
    assert waves == {"completeness": 0, "afford": 1, "letter": 2}


def test_waves_cut_cycles():
    caps = [CapabilitySpec(id="a", kind="activity", depends_on=["b"]),
            CapabilitySpec(id="b", kind="activity", depends_on=["a"]),
            CapabilitySpec(id="c", kind="activity", depends_on=["b", "missing"])]
    waves = tg.activity_waves(caps, ["a", "b", "c"])
    assert set(waves) == {"a", "b", "c"}
    assert all(isinstance(w, int) and w >= 0 for w in waves.values())
    assert waves["c"] >= 1


# --------------------------------------------------------------------------- shared schemas
def test_later_waves_see_the_authored_output_schema():
    need = CodeNeed(purpose="activity", upstream=[{"id": "completeness", "name": "Completeness check"},
                                                  {"id": "intake", "output_schema": {"type": "object"}}])
    tg.share_upstream_schemas(need, {"completeness": {"output_schema": COMPLETENESS_OUT},
                                     "intake": {"output_schema": {"type": "string"}}})
    assert need.upstream[0]["output_schema"] == COMPLETENESS_OUT
    assert need.upstream[1]["output_schema"] == {"type": "object"}  # an existing schema is kept


def test_renaming_an_upstream_field_is_a_contract_issue():
    need = CodeNeed(purpose="activity", upstream=[{"id": "completeness", "output_schema": COMPLETENESS_OUT}])
    req = CodeRequirement(name="affordability_calculation", input_schema={
        "type": "object", "properties": {"equipment_cost_gbp": {"type": "number"},
                                         "annual_turnover": {"type": "number"}, "term_months": {"type": "integer"}}})
    issues = _renamed_upstream_fields(need, req)
    assert len(issues) == 1
    assert "'equipment_cost_gbp' (the feeding step returns 'equipment_cost')" in issues[0]
    assert "annual_turnover'" not in issues[0] and "term_months" not in issues[0]


def test_a_record_input_is_not_a_renamed_field_and_contracts_skip_the_check():
    # The claim workflow: the record input `incident` was refused as a "rename" of the fields inside it.
    upstream_out = {"type": "object", "properties": {"incident": {"type": "object", "properties": {
        "incident_date": {"type": "string"}, "loss_amount_gbp": {"type": "number"}}}}}
    need = CodeNeed(purpose="activity", upstream=[{"id": "intake", "output_schema": upstream_out}])
    req = CodeRequirement(name="claim_check", input_schema={"type": "object", "properties": {"incident": {
        "type": "object", "properties": {"incident_date": {"type": "string"}, "loss_amount_gbp": {"type": "number"}}}}})
    assert _renamed_upstream_fields(need, req) == []
    # A record whose inner fields are renamed is still caught, one level down.
    req.input_schema["properties"]["incident"]["properties"] = {"loss_amount": {"type": "number"}}
    assert _renamed_upstream_fields(need, req)
    # With a data contract fixing the input schema, the check is skipped.
    need.contract = {"input_schema": {"type": "object"}}
    assert _renamed_upstream_fields(need, req) == []


# --------------------------------------------------------------------------- the layer
def test_the_layer_builds_wave_by_wave(monkeypatch):
    calls = []

    async def fake_resolve(self, ctx, needs, concurrency):
        calls.append([(n.capability["id"], [dict(u) for u in n.upstream]) for n in needs])
        out = []
        for n in needs:
            cid = n.capability["id"]
            schema = COMPLETENESS_OUT if cid == "completeness" else {"type": "object", "properties": {
                f"{cid}_result": {"type": "number"}}}
            out.append(CodeResolution(status="built", name=f"{cid}_activity", version=1, tool_id=f"t-{cid}",
                                      output_schema=schema, created=True,
                                      requirement=CodeRequirement(name=f"{cid}_activity", purpose="activity")))
        return out

    monkeypatch.setattr(tg.ActivityGapLayer, "_resolve", fake_resolve)
    ctx = PipelineContext(query="Assess equipment finance", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Assess equipment finance", workflow_name="sme", capabilities=_caps())
    run(tg.ActivityGapLayer().process(ctx, _next))

    assert [[cid for cid, _ in wave] for wave in calls] == [["completeness"], ["afford"], ["letter"]]
    # `letter` depends directly on `completeness` and sees its authored output schema.
    assert {u["id"]: u.get("output_schema") for u in calls[2][0][1]}["completeness"] == COMPLETENESS_OUT
    assert ctx.metadata["activity_bindings"] == {"completeness": "completeness_activity",
                                                 "afford": "afford_activity", "letter": "letter_activity"}
    assert [c["kind"] for c in ctx.metadata[tg.plan_control.CREATED_KEY]] == ["activity"] * 3
    statuses = [e for e in ctx.events if e.event == "status"]
    assert any("stage 1 of 3" in str(e.data) for e in statuses)


def test_with_a_full_data_contract_everything_builds_at_once(monkeypatch):
    calls = []

    async def fake_resolve(self, ctx, needs, concurrency):
        calls.append([n.capability["id"] for n in needs])
        return [CodeResolution(status="reused", name=n.capability["id"], version=1) for n in needs]

    def fake_need(self, ctx, cap, by_id):
        return CodeNeed(purpose="activity", capability={"id": cap.id},
                        contract={"input_schema": {"type": "object"}, "output_schema": {"type": "object"}})

    monkeypatch.setattr(tg.ActivityGapLayer, "_resolve", fake_resolve)
    monkeypatch.setattr(tg.ActivityGapLayer, "_need_for", fake_need)
    ctx = PipelineContext(query="g", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="g", workflow_name="sme", capabilities=_caps())
    run(tg.ActivityGapLayer().process(ctx, _next))
    assert calls == [["completeness", "afford", "letter"]]
