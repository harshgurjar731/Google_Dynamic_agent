"""The planner-executor pattern through agent handoffs: expansion, wiring and the run itself."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from app.core.context import PipelineContext
from app.core.specs import CapabilitySpec, WorkflowSpec
from app.layers.workflow.oversight_layer import _runtime_archetype
from app.layers.workflow.pattern_expansion_layer import PatternExpansionLayer, children_of, wire_handoffs
from app.layers.workflow.topology_layer import StepTopologyLayer


def run(coro):
    return asyncio.run(coro)


async def _next(ctx):
    return ctx


def _planner(patterns=("planner_executor",), subs=None, **kw):
    arch = {"primary_type": "goal", "patterns": list(patterns), "action_authority": "recommend",
            "reversibility": "correctable", "reflection_criteria": ["Cites the policy"], "max_tool_rounds": 8,
            "sub_agents": subs if subs is not None else [
                {"name": "Research Agent", "role": "Finds the facts", "type": "task", "stages": ["research"]},
                {"name": "Critic", "role": "Checks the draft", "type": "critic"}]}
    return CapabilitySpec(id="plan", name="Plan and execute", purpose="Answer the case", kind="agent",
                          inputs=["case"], archetype=arch, **kw)


def _ctx(*caps) -> PipelineContext:
    ctx = PipelineContext(query="g", client=object())
    ctx.workflow_spec = WorkflowSpec(goal="Answer the case", workflow_name="cases", capabilities=list(caps))
    return ctx


# --------------------------------------------------------------------------- expansion
def test_sub_agents_become_handoff_capabilities():
    ctx = run(PatternExpansionLayer().process(_ctx(_planner()), _next))
    spec = ctx.workflow_spec
    children = children_of(spec, "plan")
    assert [c.id for c in children] == ["plan__research_agent", "plan__critic"]
    research, critic = children
    assert research.kind == "agent" and research.tier == "use_case" and research.expanded_from == "plan"
    assert research.purpose == "Finds the facts" and research.inputs == ["case"] and research.outputs == []
    assert research.process_stage == "research"
    assert research.archetype["primary_type"] == "task"
    assert research.archetype["patterns"] == ["tool_using_react"]
    assert research.archetype["oversight"]["model"] == "not_applicable"
    assert critic.archetype["patterns"] == ["tool_using_react", "reflective"]
    assert critic.archetype["reflection_criteria"] == ["Cites the policy"]
    parent = spec.capabilities[0].archetype
    assert [s["capability_id"] for s in parent["sub_agents"]] == ["plan__research_agent", "plan__critic"]
    assert "multi_agent" in parent["patterns"]
    added = next(e.data for e in ctx.events if e.event == "pattern_expansion")["added"]
    assert [a["parent"] for a in added] == ["plan", "plan"]


def test_expansion_is_idempotent():
    ctx = run(PatternExpansionLayer().process(_ctx(_planner()), _next))
    ctx = run(PatternExpansionLayer().process(ctx, _next))
    assert len(ctx.workflow_spec.capabilities) == 3
    assert ctx.layer_summary("pattern_expansion") == "No sub-agents to add."


def test_ids_never_clash():
    taken = CapabilitySpec(id="plan__critic", name="Existing", kind="activity")
    ctx = run(PatternExpansionLayer().process(_ctx(_planner(), taken), _next))
    assert [c.id for c in children_of(ctx.workflow_spec, "plan")] == ["plan__research_agent", "plan__critic_2"]


def test_reuse_and_plain_planners_are_skipped():
    reused = _planner(reuse_agent_id="agent-7")
    plain = _planner(subs=[])  # a planner-executor without named sub-agents writes and runs its own plan
    plain.id = "plain"
    single = _planner(patterns=("tool_using_react",))
    single.id = "single"
    ctx = run(PatternExpansionLayer().process(_ctx(reused, plain, single), _next))
    assert len(ctx.workflow_spec.capabilities) == 3
    assert "multi_agent" not in plain.archetype["patterns"]


# --------------------------------------------------------------------------- topology
def test_topology_leaves_sub_agents_out():
    ctx = run(PatternExpansionLayer().process(_ctx(_planner(), CapabilitySpec(
        id="send", name="Send", purpose="Send the answer", kind="activity", depends_on=["plan"])), _next))
    layer = StepTopologyLayer()
    _system, user = layer.build_prompt(ctx)
    assert '"plan"' in user and '"send"' in user
    assert "plan__research_agent" not in user and "plan__critic" not in user
    layer.fallback(ctx)
    assert [s["id"] for s in ctx.workflow_spec.topology["steps"]] == ["plan", "send"]


# --------------------------------------------------------------------------- wiring
class _Agents:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def update_async(self, agent_id, **kw):
        if self.fail:
            raise RuntimeError("agents API down")
        self.calls.append((agent_id, kw))


def test_handoffs_are_wired_after_provisioning():
    ctx = run(PatternExpansionLayer().process(_ctx(_planner()), _next))
    agents = _Agents()
    ctx.client = SimpleNamespace(agents=agents)
    ctx.workflow_spec.provisioned_agents = {"plan": {"agent_id": "A-plan"},
                                            "plan__research_agent": {"agent_id": "A-research"},
                                            "plan__critic": {"agent_id": "A-critic"}}
    run(wire_handoffs(ctx))
    assert agents.calls == [("A-plan", {"handoffs": ["A-research", "A-critic"]})]


def test_wiring_skips_what_was_not_provisioned_and_never_raises():
    ctx = run(PatternExpansionLayer().process(_ctx(_planner()), _next))
    agents = _Agents()
    ctx.client = SimpleNamespace(agents=agents)
    ctx.workflow_spec.provisioned_agents = {"plan": {"agent_id": "A-plan"}}
    run(wire_handoffs(ctx))
    assert agents.calls == []

    ctx.workflow_spec.provisioned_agents["plan__critic"] = {"agent_id": "A-critic"}
    ctx.client = SimpleNamespace(agents=_Agents(fail=True))
    run(wire_handoffs(ctx))
    status = [e.data["message"] for e in ctx.events if e.event == "status"]
    assert any("could not be linked" in m for m in status)


# --------------------------------------------------------------------------- oversight stamp
def test_oversight_stamps_the_handoff_flag():
    ctx = run(PatternExpansionLayer().process(_ctx(_planner()), _next))
    parent = _runtime_archetype(ctx.workflow_spec.capabilities[0].archetype)
    assert parent["handoffs"] is True and "multi_agent" in parent["patterns"]
    assert parent["max_tool_rounds"] == 8 and parent["reflection_passes"] == 1
    child = _runtime_archetype(ctx.workflow_spec.capabilities[1].archetype)
    assert child["handoffs"] is False
    assert _runtime_archetype(_planner(subs=[]).archetype)["handoffs"] is False


# --------------------------------------------------------------------------- the run
class _Conversations:
    """Scripted server-side handoff conversation."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.started = None
        self.appended = []

    def start(self, **kw):
        self.started = kw
        return self.responses.pop(0)

    def append(self, **kw):
        self.appended.append(kw)
        return self.responses.pop(0)


def test_run_with_handoffs_executes_our_tools_and_returns_the_final_answer(monkeypatch):
    from app.services import tool_registry
    from app.services.workflow_engine import step_runners

    executed = []

    async def route(name, args, version=None):
        executed.append((name, args))
        return json.dumps({"policy": "P-12", "limit": 5000})

    monkeypatch.setattr(tool_registry, "_route_tool", route)
    convo = _Conversations([
        {"conversation_id": "c1", "outputs": [
            {"type": "message.output", "content": "Planning: research first."},
            {"type": "agent.handoff", "next_agent_id": "A-research"},
            {"type": "function.call", "name": "lookup_policy", "arguments": '{"case": "C-1"}', "tool_call_id": "t1"}]},
        {"conversation_id": "c1", "outputs": [
            {"type": "agent.handoff", "next_agent_id": "A-critic"},
            {"type": "message.output", "content": [{"type": "text", "text": "Approved under "},
                                                   {"type": "text", "text": "policy P-12."}]}]},
    ])
    client = SimpleNamespace(conversations=convo)
    answer, rounds, hit_limit, agents = run(step_runners.run_with_handoffs(client, "A-plan", "Case C-1", "plan"))

    assert answer == "Approved under policy P-12."
    assert rounds == 2 and hit_limit is False
    assert agents == ["A-plan", "A-research", "A-critic"]
    assert convo.started == {"agent_id": "A-plan", "inputs": "Case C-1", "handoff_execution": "server"}
    assert executed == [("lookup_policy", {"case": "C-1"})]
    result = convo.appended[0]["inputs"][0]
    assert convo.appended[0]["conversation_id"] == "c1"
    assert result["type"] == "function.result" and result["tool_call_id"] == "t1"
    assert json.loads(result["result"]) == {"policy": "P-12", "limit": 5000}


def test_run_with_handoffs_stops_at_its_round_limit(monkeypatch):
    from app.services import tool_registry
    from app.services.workflow_engine import step_runners

    async def route(name, args, version=None):
        return "ok"

    monkeypatch.setattr(tool_registry, "_route_tool", route)
    looping = {"conversation_id": "c2", "outputs": [
        {"type": "message.output", "content": "still working"},
        {"type": "function.call", "name": "t", "arguments": "not json", "id": "x"}]}
    convo = _Conversations([looping] * 4)
    answer, rounds, hit_limit, _ = run(step_runners.run_with_handoffs(
        SimpleNamespace(conversations=convo), "A", "q", "s", max_rounds=3))
    assert (answer, rounds, hit_limit) == ("still working", 3, True)
    assert convo.appended[0]["inputs"][0]["tool_call_id"] == "x"
