"""Stages, sublayers, backtracking and the decide -> check -> repair cycle (app.core.stages)."""
from __future__ import annotations

import asyncio
import json

from app.core import decision, stages
from app.core.context import PipelineContext
from app.core.decision import DecisionLayer
from app.core.layer import Layer
from app.core.pipeline import Pipeline
from app.core.specs import WorkflowSpec
from app.core.stages import MAX_REWINDS, REPAIR_ISSUES_KEY, Stage


def _run(coro):
    return asyncio.run(coro)


class Step(Layer):
    """Records that it ran, what repairs it was handed, and the spec it saw; edits the spec."""

    def __init__(self, name, rewindable=False, log=None):
        self.name = name
        self.log = log if log is not None else []
        self.label = name.title()
        self.rewindable = rewindable

    async def process(self, ctx, next):  # noqa: A002
        # Kept outside ctx.metadata: a rewind restores the metadata snapshot.
        self.log.append({"layer": self.name, "repairs": stages.repair_issues_for(ctx, self.name),
                    "goal": ctx.workflow_spec.goal if ctx.workflow_spec else None})
        if ctx.workflow_spec is not None:
            ctx.workflow_spec.goal += f"+{self.name}"
        return await next(ctx)


class Counting(Layer):
    """Asks for a rewind to ``target`` on each run until ``times`` requests were accepted."""

    def __init__(self, name, target, times):
        self.name = name
        self.label = name
        self.target = target
        self.times = times
        self.runs = 0
        self.accepted = 0

    async def process(self, ctx, next):  # noqa: A002
        self.runs += 1
        if self.accepted < self.times and stages.request_rewind(ctx, self.name, {self.target: [f"problem {self.runs}"]},
                                                                "checks failed"):
            self.accepted += 1
        return await next(ctx)


def _ctx():
    ctx = PipelineContext(query="goal")
    ctx.workflow_spec = WorkflowSpec(goal="g")
    return ctx


def _layer_events(ctx, name):
    return [e.data["state"] for e in ctx.events if e.event == "layer" and e.data["name"] == name]


def test_the_stage_manifest_and_its_events():
    p = Pipeline("p", [Stage("design", "Design", layers=[Step("a"), Step("b")]), Step("c")])
    manifest = p.manifest()
    assert manifest[0]["stage"] is True and [c["name"] for c in manifest[0]["children"]] == ["a", "b"]
    assert manifest[1]["name"] == "c"
    ctx = _run(p.execute(_ctx()))
    pipeline_event = next(e for e in ctx.events if e.event == "pipeline")
    assert pipeline_event.data["layers"] == manifest
    assert _layer_events(ctx, "design") == ["active", "completed"]
    assert _layer_events(ctx, "a") == ["active", "completed"]
    assert ctx.metadata.get("log") is None


def test_a_layer_inserted_beside_a_staged_layer_joins_its_stage():
    p = Pipeline("p", [Stage("design", layers=[Step("a"), Step("b")]), Step("c")])
    p.add(Step("x"), after="a")
    p.add(Step("y"), before="c")
    assert [l.name for l in p.layers] == ["a", "x", "b", "y", "c"]
    assert [l.name for l in p.stages[0].layers] == ["a", "x", "b"]
    assert [e["name"] for e in p.manifest()] == ["design", "y", "c"]


def test_a_rewind_restores_the_spec_and_reruns_with_the_problems():
    log = []
    check = Counting("check", target="a", times=1)
    p = Pipeline("p", [Step("a", rewindable=True, log=log), Step("b", log=log), check, Step("d", log=log)])
    ctx = _run(p.execute(_ctx()))
    assert [r["layer"] for r in log] == ["a", "b", "a", "b", "d"]
    # The re-run starts from the spec as it was before a first ran, and is handed the problems.
    assert log[2]["goal"] == "g" and log[2]["repairs"] == ["problem 1"]
    assert ctx.workflow_spec.goal == "g+a+b+d"
    rewind = next(e.data for e in ctx.events if e.event == "rewind")
    assert rewind["to"] == "a" and rewind["from"] == "check" and rewind["round"] == 1
    assert rewind["reset"] == ["a", "b", "check", "d"]


def test_rewinds_are_bounded():
    log = []
    check = Counting("check", target="a", times=99)
    p = Pipeline("p", [Step("a", rewindable=True, log=log), check])
    ctx = _run(p.execute(_ctx()))
    assert check.accepted == MAX_REWINDS and check.runs == MAX_REWINDS + 1
    assert [r["layer"] for r in log] == ["a"] * (MAX_REWINDS + 1)
    assert len([e for e in ctx.events if e.event == "rewind"]) == MAX_REWINDS
    assert stages.request_rewind(ctx, "check", {"a": ["again"]}) is False
    assert stages.request_rewind(_ctx(), "check", {"a": [""]}) is False


class Sized(DecisionLayer):
    name = "sizing"
    phase = "sizing"

    def build_prompt(self, ctx):
        return "system", "Choose n."

    def apply(self, ctx, data):
        ctx.metadata["n"] = data.get("n")

    def postconditions(self, ctx):
        return [] if (ctx.metadata.get("n") or 0) >= 2 else ["n must be at least 2"]


def _script(monkeypatch, *answers):
    prompts = []
    queue = list(answers)

    async def decide(client, model=None, system="", user="", **kw):
        prompts.append(user)
        return json.dumps(queue.pop(0))

    monkeypatch.setattr(decision, "decide", decide)
    return prompts


async def _end(c):
    return c


def test_a_decision_repairs_itself_from_its_postconditions(monkeypatch):
    prompts = _script(monkeypatch, {"n": 1, "reasoning": "small"}, {"n": 3})
    ctx = _run(Sized().process(_ctx(), _end))
    assert ctx.metadata["n"] == 3
    assert "n must be at least 2" in prompts[1] and "YOUR PREVIOUS ANSWER" in prompts[1]
    subs = [(e.data["id"], e.data["state"]) for e in ctx.events if e.event == "sublayer"]
    assert ("decide", "completed") in subs and ("check", "completed") in subs
    assert "unresolved_postconditions" not in ctx.metadata


def test_problems_handed_back_by_a_rewind_go_into_the_prompt(monkeypatch):
    prompts = _script(monkeypatch, {"n": 5})
    ctx = _ctx()
    ctx.metadata[REPAIR_ISSUES_KEY] = {"sizing": ["n overflowed the batch"]}
    _run(Sized().process(ctx, _end))
    assert "PROBLEMS FOUND IN YOUR PREVIOUS DESIGN" in prompts[0] and "n overflowed the batch" in prompts[0]
    first = next(e.data for e in ctx.events if e.event == "sublayer")
    assert first["label"] == "Fix what the checks found"
    assert ctx.metadata[REPAIR_ISSUES_KEY] == {}


def test_unresolved_problems_are_recorded(monkeypatch):
    _script(monkeypatch, {"n": 0}, {"n": 1}, {"n": 1})
    ctx = _run(Sized().process(_ctx(), _end))
    assert ctx.metadata["unresolved_postconditions"] == {"sizing": ["n must be at least 2"]}
