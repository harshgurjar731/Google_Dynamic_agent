"""Agent archetypes: the P2P mapping, the precedence order (process document over MUST guidance over rules over SHOULD
guidance), the invariants, and AgentArchetypeLayer. The model decision is stubbed."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.catalog import store as catalog_store
from app.core import decision
from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, WorkflowSpec
from app.knowledge import industry_pipeline
from app.knowledge import pipeline as guidance_pipeline
from app.layers.agent import archetype, archetype_rules as rules
from app.layers.agent.archetype_layer import AgentArchetypeLayer
from app.process import pipeline as process_pipeline
from app.process import recommendations

FIXTURE = Path(__file__).parent / "fixtures" / "p2p_recommendations.json"


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _guidance(gid, strength, effect, score=1.0, conditions=None, applies=None, title=None):
    return {"id": gid, "strength": strength, "effect": effect, "score": score, "conditions": conditions or [],
            "applies": applies, "title": title or f"guidance {gid}"}


# --------------------------------------------------------------------------- the P2P mapping
def test_the_p2p_items_map_to_task_agents_carrying_their_oversight():
    """The bundle does not hold the original analysis; this pins what the importer and the rules give for the P2P
    fixture: every item is a tool-using task agent, and each item's oversight model is carried over."""
    parsed = recommendations.parse(FIXTURE.read_bytes())
    out = []
    for rec in parsed["recommendations"]:
        doc = recommendations.to_process_document(rec, parsed["engagement"])
        partials, decided = rules.deterministic(doc, None, None, [])
        spec = rules.resolve("workflow", partials)
        out.append((rec["l3"], spec.primary_type, spec.patterns, spec.oversight.model))
        assert decided is False  # the type is left to the model (or the default)
    assert all(t == "task" and p == ["tool_using_react"] for _, t, p, _ in out)
    assert [m for *_, m in out] == ["human_on_the_loop", "human_out_of_the_loop", "human_in_the_loop", "not_applicable",
                                    "human_in_the_loop", "not_applicable", "human_in_the_loop", "human_on_the_loop"]


def test_p2p_execution_profiles_map_through_the_rules():
    invoice = {"execution_profile": {"workflow_determinism": "variable_steps", "input_variability": "mixed_formats"},
               "integrations": {"systems": [{"name": "ERP"}]}}
    spec = rules.resolve("workflow", rules.deterministic(invoice, None, None, [])[0])
    assert spec.primary_type == "task" and spec.patterns == ["tool_using_react", "planner_executor"]
    assert spec.source == "rules"

    payment = {"execution_profile": {"workflow_determinism": "fixed_steps"},
               "governance": {"action_authority": "transact", "reversibility": "financial_impact"}}
    spec = rules.resolve("workflow", rules.deterministic(payment, None, None, [])[0])
    assert spec.primary_type == "task" and "reflective" in spec.patterns  # it moves money

    sourcing = {"execution_profile": {"workflow_determinism": "open_ended"}}
    spec = rules.resolve("workflow", rules.deterministic(sourcing, None, None, [])[0])
    assert spec.primary_type == "goal" and "planner_executor" in spec.patterns
    assert spec.model_preference == "reasoning"
    assert spec.oversight.model == "human_in_the_loop"  # a goal agent is never unsupervised

    buyer_chat = {"execution_profile": {"interaction_mode": "user_dialogue"}}
    assert rules.resolve("workflow", rules.deterministic(buyer_chat, None, None, [])[0]).primary_type == \
        "conversational"


# --------------------------------------------------------------------------- precedence
FIXED = {"execution_profile": {"workflow_determinism": "fixed_steps"}}


def test_must_guidance_beats_rules_and_should_guidance_does_not():
    must = [_guidance(1, "must", {"archetype.primary_type": "goal"})]
    spec = rules.resolve("workflow", rules.deterministic(FIXED, None, None, must)[0])
    assert spec.primary_type == "goal" and spec.source == "guidance" and spec.guidance_ids == [1]
    assert any("guidance chose goal over rules's task" in c for c in spec.conflicts)

    should = [_guidance(2, "should", {"archetype.primary_type": "goal"})]
    spec = rules.resolve("workflow", rules.deterministic(FIXED, None, None, should)[0])
    assert spec.primary_type == "task" and spec.source == "rules"


def test_a_process_document_beats_must_guidance_and_the_conflict_is_recorded():
    doc = {**FIXED, "agent_design": {"primary_type": "conversational"}}
    must = [_guidance(1, "must", {"archetype.primary_type": "goal"})]
    spec = rules.resolve("workflow", rules.deterministic(doc, None, None, must)[0])
    assert spec.primary_type == "conversational" and spec.source == "document"
    assert any(c.startswith("document chose conversational over guidance's goal") for c in spec.conflicts)
    assert "The process document decides it." in spec.rationale


def test_guidance_with_unknown_conditions_is_not_applied_deterministically():
    items = [_guidance(1, "must", {"archetype.primary_type": "goal"},
                       conditions=[{"attribute": "governance.risk.rating", "op": "eq", "value": "high"}]),
             _guidance(2, "must", {"archetype.primary_type": "goal"},
                       conditions=[{"attribute": "governance.risk.rating", "op": "eq", "value": "high"}],
                       applies="unknown")]
    assert rules.from_guidance(items, ("must",)) is None
    items[1]["applies"] = "true"
    assert rules.from_guidance(items, ("must",))["guidance_ids"] == [2]


def test_the_strongest_guidance_item_wins_a_field():
    items = [_guidance(1, "should", {"archetype.model_preference": "fast"}, score=0.9),
             _guidance(2, "should", {"archetype.model_preference": "vision"}, score=0.2)]
    assert rules.from_guidance(items, ("should",))["model_preference"] == "fast"


# --------------------------------------------------------------------------- patterns and stages
def test_patterns_add_and_remove_and_the_rounds_bounds_hold():
    items = [_guidance(1, "should", {"archetype.patterns.add": ["reflective", "multi_agent"],
                                     "archetype.max_tool_rounds": 99}),
             _guidance(2, "must", {"archetype.patterns.remove": "multi_agent"})]
    spec = rules.resolve("workflow", rules.deterministic({}, None, None, items)[0])
    assert spec.patterns == ["tool_using_react", "reflective"]
    assert spec.max_tool_rounds == 20
    low = rules.resolve("workflow", [{"source": "guidance", "max_tool_rounds": 0}])
    assert low.max_tool_rounds == 1
    bad = rules.resolve("workflow", [{"source": "guidance", "max_tool_rounds": "many"}])
    assert bad.max_tool_rounds is None
    convo = rules.resolve("agent", [{"source": "rules", "patterns_add": ["planner_executor"]}])
    assert "planner_executor" not in convo.patterns  # a conversational agent does not plan ahead


def test_sub_agent_stage_assignment_comes_from_the_document():
    doc = {"agent_design": {"sub_agents": [
        {"name": "Extractor", "type": "task", "stages": ["capture"]},
        {"name": "Checker", "type": "critic", "stages": ["verify"]},
        {"name": "Planner", "type": "planner", "stages": ["plan"]},
    ]}}
    checker = rules.resolve("workflow", [rules.from_document(doc, CapabilitySpec(id="c", process_stage="verify"))])
    assert checker.primary_type == "task" and "reflective" in checker.patterns
    planner = rules.resolve("workflow", [rules.from_document(doc, {"process_stage": "plan"})])
    assert "planner_executor" in planner.patterns
    whole = rules.resolve("workflow", [rules.from_document(doc, None)])
    assert "multi_agent" in whole.patterns and [s["name"] for s in whole.sub_agents] == ["Extractor", "Checker",
                                                                                          "Planner"]
    assert rules.from_document({}, None) is None


# --------------------------------------------------------------------------- the default
def test_the_default_is_how_agents_were_built_before_archetypes():
    workflow = rules.resolve("workflow", [])
    assert (workflow.primary_type, workflow.patterns, workflow.source) == ("task", ["tool_using_react"], "default")
    chat = rules.resolve("agent", [])
    assert chat.primary_type == "conversational" and chat.patterns == ["tool_using_react"]


# --------------------------------------------------------------------------- the layer
@pytest.fixture
def knowledge(monkeypatch):
    state = {"facts": {}, "items": [], "applied": [], "asked": []}
    monkeypatch.setattr(process_pipeline, "active", lambda ctx: state["facts"])
    monkeypatch.setattr(guidance_pipeline, "items", lambda ctx: state["items"])
    monkeypatch.setattr(guidance_pipeline, "record_applied",
                        lambda ctx, layer, ids, how, target=None: state["applied"].append((list(ids), target)))
    for mod in (process_pipeline, guidance_pipeline, industry_pipeline):
        monkeypatch.setattr(mod, "block", lambda ctx, view, *a, **k: "")
        monkeypatch.setattr(mod, "record_refs", lambda *a, **k: [])
    return state


def _scripted(monkeypatch, state, reply):
    async def decide(client, model, system, user, **kw):
        state["asked"].append(user)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply)

    monkeypatch.setattr(decision, "decide", decide)


def _workflow_ctx():
    ctx = PipelineContext(query="Process invoices", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Process invoices", capabilities=[
        CapabilitySpec(id="extract", name="Extract", purpose="Read the invoice", kind="agent"),
        CapabilitySpec(id="verify", name="Verify", purpose="Check the totals", kind="agent", process_stage="verify"),
        CapabilitySpec(id="post", name="Post", purpose="Post it", kind="activity"),
    ])
    return ctx


def test_the_layer_asks_the_model_only_for_what_is_undecided(knowledge, monkeypatch):
    knowledge["facts"] = {"agent_design": {"sub_agents": [{"name": "Checker", "type": "critic", "stages": ["verify"]},
                                                          {"name": "Reader", "type": "task", "stages": ["read"]}]}}
    _scripted(monkeypatch, knowledge, {"decisions": [
        {"id": "extract", "primary_type": "task", "patterns": ["planner_executor", "made_up"], "confidence": "high",
         "rationale": "Many formats."},
        {"id": "verify", "primary_type": "goal"},  # not asked about: ignored
    ], "reasoning": "One was undecided."})
    ctx = _workflow_ctx()
    run(AgentArchetypeLayer("workflow").process(ctx, _next))
    assert len(knowledge["asked"]) == 1
    asked = knowledge["asked"][0]
    assert "- extract / Extract" in asked and "verify" not in asked.split("WORK TO CLASSIFY:")[1].split("\n")[1]
    caps = {c.id: c for c in ctx.workflow_spec.capabilities}
    assert caps["extract"].archetype["source"] == "llm" and "planner_executor" in caps["extract"].archetype["patterns"]
    assert caps["extract"].archetype["confidence"] == 0.9
    assert caps["verify"].archetype["source"] == "document" and "reflective" in caps["verify"].archetype["patterns"]
    assert caps["post"].archetype is None
    event = [e for e in ctx.events if e.event == "archetype"][0]
    assert [d["id"] for d in event.data["decisions"]] == ["extract", "verify"]
    assert "One was undecided." in ctx.layer_summary("agent_archetype")


def test_the_layer_skips_the_model_when_the_facts_decide_everything(knowledge, monkeypatch):
    knowledge["facts"] = FIXED
    knowledge["items"] = [_guidance(7, "should", {"archetype.patterns.add": "reflective"})]
    _scripted(monkeypatch, knowledge, AssertionError("the model must not be asked"))
    ctx = _workflow_ctx()
    run(AgentArchetypeLayer("workflow").process(ctx, _next))
    assert knowledge["asked"] == []
    assert all(c.archetype["primary_type"] == "task" for c in ctx.workflow_spec.capabilities if c.kind == "agent")
    assert knowledge["applied"] == [([7], "extract"), ([7], "verify")]


def test_the_layer_keeps_the_default_when_the_model_fails(knowledge, monkeypatch):
    _scripted(monkeypatch, knowledge, RuntimeError("model down"))
    ctx = _workflow_ctx()
    run(AgentArchetypeLayer("workflow").process(ctx, _next))
    for c in ctx.workflow_spec.capabilities:
        if c.kind == "agent":
            assert c.archetype["primary_type"] == "task" and c.archetype["source"] == "default"
    assert "defaults were used" in ctx.layer_summary("agent_archetype")


# --------------------------------------------------------------------------- chat and reuse
def test_the_chat_layer_decides_the_one_agent(knowledge, monkeypatch):
    knowledge["facts"] = {"execution_profile": {"interaction_mode": "user_dialogue"}}
    _scripted(monkeypatch, knowledge, AssertionError("decided by the rules"))
    ctx = PipelineContext(query="An agent that answers supplier questions", client=object())
    layer = AgentArchetypeLayer("agent")
    assert layer.should_run(ctx)
    run(layer.process(ctx, _next))
    assert ctx.agent_spec.archetype.primary_type == "conversational"
    assert ctx.agent_spec.rationale["archetype"].startswith("Built-in rules: interaction mode user_dialogue")
    ctx.agent_id = "existing"
    assert not layer.should_run(ctx)


def test_reuse_compatibility_holds(monkeypatch):
    tags = {"a-task": {"has_agent_type": [{"id": "agent_type.task"}]}, "a-none": {}}
    monkeypatch.setattr(catalog_store, "annotations_for", lambda kind, aid: tags.get(aid, {}))
    assert archetype.compatible("a-task", {"primary_type": "task"})
    assert not archetype.compatible("a-task", {"primary_type": "goal"})
    assert archetype.compatible("a-none", {"primary_type": "goal"})  # untagged agents are not refused
    assert archetype.compatible("a-task", {"primary_type": "none"})

    def broken(kind, aid):
        raise RuntimeError("no catalog")

    monkeypatch.setattr(catalog_store, "annotations_for", broken)
    assert archetype.compatible("a-task", {"primary_type": "goal"})
