"""The Verify stage: designs test scenarios from the process rules, dry-runs each one end
to end (connectors and reviews stubbed), checks steps, typed outputs and expected
outcomes, and repairs what fails through Refine with AI — keeping only repairs that help.

All 17 failed dry runs of one plan were one agent timing out, and repairs rewrote three
working activities: transient failures are never repaired. A repair once added a step to
produce a field a test had invented: expectations must name real fields. "Expects £98.00
for simplicity" failed a correct workflow that produced £98.06: expectations are reviewed
before any repair. Only data-describing guardrail categories are relaxed, never
jailbreaking or harm, and only on agents this plan created. Agents with live connectors
are not stubbed; their scenarios carry a warning.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.decision import LONG_TIMEOUT_MS, decide, parse_json
from app.core.layer import NextFn
from app.core.stages import emit_sublayer
from app.layers.workflow import plan_control
from app.layers.workflow.base import WorkflowDecisionLayer, WorkflowStepLayer

logger = logging.getLogger(__name__)

SCENARIOS_KEY = "dry_run_scenarios"
RESULT_KEY = "dry_run"
CONFIRM_REPAIR_KEY = "dry_run_confirm_repair"
PROPOSE_ATTEMPTS = 2
SCENARIO_CONCURRENCY = 3
TRANSIENT_WAIT = 4.0
RELAXABLE_CATEGORIES = {"pii", "financial", "health", "law"}
_MAX_EXPECTATIONS = 8
_OPS = ("equals", "in", "exists", "min", "max")
_STEP_PATH = re.compile(r"^step_(.+?)_output(?:\.|$)")

SCENARIO_SYSTEM_PROMPT = """You design test scenarios for an automated workflow, to be dry-run end to end before it is published.

Each scenario is one realistic case the workflow must handle, drawn from the process rules, controls and exceptions you are given: the usual case first, then the cases that exercise its decisions (a rule that rejects, a threshold that routes to review, an exception path).

For each scenario give:
- "name": a short title;
- "description": what the case tests and why;
- "input": a complete run input that satisfies the workflow's input schema exactly (every required field, the declared types and enums, realistic values, no placeholders, no file inputs);
- "expectations": at most 8 checks on what the workflow must produce. Each check has a "path" and one operator:
  - the path is a full path into a step's output: step_<id>_output.<record>.<field> (use the record and field names the output schemas declare; never invent a field);
  - operators: "equals" (an exact value), "in" (a list of acceptable values), "exists" (true or false), "min" and/or "max" (numbers).
Compute every expected figure exactly from the input and the rules (no rounding "for simplicity"); when a figure cannot be computed exactly, use min/max bounds or exists instead of equals.

Return JSON:
{"scenarios": [{"name": "...", "description": "...", "input": {}, "expectations": [{"path": "step_<id>_output.<record>.<field>", "equals": "..."}]}],
 "reasoning": "..."}"""

SCENARIO_USER_PROMPT = """WORKFLOW STEPS:
{steps}

INPUT SCHEMA:
{input_schema}

EXAMPLE INPUT:
{example}
{wiring}

Design {count} scenario(s)."""

EXPECTATION_REVIEW_SYSTEM = """You review failed test expectations of a workflow dry run. Every run below completed without errors; only some expectations did not match.

For each miss decide who is wrong:
- "workflow" when the workflow's actual value is correct for the input and the rules and the expectation was wrong (a rounding shortcut, an invented convention, a mis-computed figure, a different but valid wording);
- "expectation_ok" when the expectation is right and the workflow produced a wrong result.
Judge from the scenario input, the rule the scenario describes, and exact arithmetic. When unsure, answer "expectation_ok".

Return JSON:
{"verdicts": [{"scenario": "name", "path": "...", "verdict": "workflow | expectation_ok", "why": "..."}]}"""


def _settings() -> Any:
    from app.config import settings

    return settings


def _definition(ctx: PipelineContext) -> Any:
    from app.layers.workflow.finalize_layers import _DEFINITION_KEY

    return ctx.metadata.get(_DEFINITION_KEY)


def _set_definition(ctx: PipelineContext, definition: Any) -> None:
    from app.layers.workflow.finalize_layers import _DEFINITION_KEY

    ctx.metadata[_DEFINITION_KEY] = definition


def _catalog(ctx: PipelineContext) -> Dict[str, Dict[str, Any]]:
    from app.layers.workflow.dataflow_layer import _activities_map

    spec = getattr(ctx, "workflow_spec", None)
    return _activities_map(spec) if spec is not None and spec.inventory else {}


# --------------------------------------------------------------------------- scenarios
class ScenarioDesignLayer(WorkflowDecisionLayer):
    name = "scenario_design"
    label = "Design test scenarios"
    phase = "scenario_design"
    process_view = "data_flow"
    timeout_ms = LONG_TIMEOUT_MS
    temperature = 0.2
    max_repairs = 2
    status_message = "Designing test scenarios…"

    def should_run(self, ctx: Any) -> bool:
        return bool(getattr(_settings(), "WORKFLOW_DRY_RUN", True)) and _definition(ctx) is not None \
            and super().should_run(ctx)

    def build_prompt(self, ctx: PipelineContext) -> Tuple[str, str]:
        from app.layers.workflow import data_contract_layer as dc
        from app.layers.workflow.input_schema_layer import example_for

        d = _definition(ctx)
        steps = [{"id": s.id, "type": getattr(s.type, "value", s.type), "description": s.description,
                  "next_steps": s.next_steps, "output_schema": (s.config or {}).get("output_schema"),
                  "tool_name": (s.config or {}).get("tool_name")} for s in d.steps]
        catalog = _catalog(ctx)
        for st in steps:
            if st["tool_name"] and not st["output_schema"]:
                st["output_schema"] = (catalog.get(st["tool_name"]) or {}).get("output")
        user = SCENARIO_USER_PROMPT.format(
            steps=json.dumps(steps, ensure_ascii=False, default=str)[:20000],
            input_schema=json.dumps(d.input_schema, ensure_ascii=False, default=str)[:12000],
            example=json.dumps(example_for(d), ensure_ascii=False, default=str)[:6000],
            wiring=dc.wiring_block(ctx.workflow_spec),
            count=int(getattr(_settings(), "WORKFLOW_DRY_RUN_SCENARIOS", 3) or 3))
        return SCENARIO_SYSTEM_PROMPT, user

    def apply(self, ctx: PipelineContext, data: Dict[str, Any]) -> None:
        out = []
        for s in data.get("scenarios") or []:
            if not isinstance(s, dict) or not isinstance(s.get("input"), dict):
                continue
            exps = []
            for e in s.get("expectations") or []:
                if isinstance(e, dict) and isinstance(e.get("path"), str) and any(k in e for k in _OPS):
                    exps.append({k: e[k] for k in ("path",) + _OPS if k in e})
            out.append({"name": str(s.get("name") or f"Scenario {len(out) + 1}")[:80],
                        "description": str(s.get("description") or "")[:300], "input": s["input"],
                        "expectations": exps[:_MAX_EXPECTATIONS]})
        if not out:
            raise ValueError("No usable scenarios were returned.")
        ctx.metadata[SCENARIOS_KEY] = out
        ctx.emit("test_scenarios", {"scenarios": out})
        ctx.set_layer_summary(self.name, f"{len(out)} scenario(s).")

    def postconditions(self, ctx: PipelineContext) -> List[str]:
        from app.workflow_inputs import run_input

        d = _definition(ctx)
        ids = {s.id for s in d.steps}
        problems = []
        for s in ctx.metadata.get(SCENARIOS_KEY) or []:
            for p in run_input.check(d, s["input"]) or []:
                problems.append(f"Scenario '{s['name']}': input — {p}")
            for e in s["expectations"]:
                sid = expectation_step(e["path"])
                if sid not in ids:
                    problems.append(f"Scenario '{s['name']}': path '{e['path']}' does not start with an existing "
                                    f"step_<id>_output")
        return problems

    def fallback(self, ctx: PipelineContext) -> None:
        from app.layers.workflow.input_schema_layer import example_for

        out = [{"name": "Designed example", "description": "The example run designed with the inputs.",
                "input": example_for(_definition(ctx)), "expectations": []}]
        ctx.metadata[SCENARIOS_KEY] = out
        ctx.emit("test_scenarios", {"scenarios": out})


# --------------------------------------------------------------------------- checking
def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(na - nb) < 1e-9
    return a == b


def _compare(actual: Any, expectation: Dict[str, Any], missing: Any = None) -> Optional[str]:
    """None when the expectation holds, else what was wrong."""
    absent = actual is missing
    if "exists" in expectation:
        if bool(expectation["exists"]) == (not absent):
            return None if len([k for k in _OPS if k in expectation]) == 1 else _compare(
                actual, {k: v for k, v in expectation.items() if k != "exists"}, missing)
        return "is missing" if expectation["exists"] else "exists but should not"
    if absent:
        return "is missing"
    if "equals" in expectation and not _same(actual, expectation["equals"]):
        return f"expected {expectation['equals']!r}, got {actual!r}"
    if "in" in expectation:
        opts = expectation["in"] if isinstance(expectation["in"], list) else [expectation["in"]]
        if not any(_same(actual, o) for o in opts):
            return f"expected one of {opts!r}, got {actual!r}"
    for op, test in (("min", lambda a, b: a >= b), ("max", lambda a, b: a <= b)):
        if op in expectation:
            a, b = _num(actual), _num(expectation[op])
            if a is None or b is None or not test(a, b):
                return f"expected {op} {expectation[op]!r}, got {actual!r}"
    return None


def expectation_step(path: Any) -> Optional[str]:
    m = _STEP_PATH.match(str(path or ""))
    return m.group(1) if m else None


def _words(name: str) -> set:
    return {w for w in re.split(r"[_\W]+", name.lower()) if w}


def check_expectation_paths(definition: Any, catalog: Dict[str, Dict[str, Any]],
                            scenarios: List[Dict[str, Any]]) -> List[str]:
    """Corrects or drops expectation paths that name fields the outputs do not declare."""
    from app.services.workflow_engine.argument_shapes import activity_contract

    outputs = {}
    for s in definition.steps:
        c = activity_contract(s, catalog) or {}
        if isinstance(c.get("output"), dict):
            outputs[s.id] = c["output"]
    notes: List[str] = []
    for sc in scenarios:
        kept = []
        for e in sc.get("expectations") or []:
            sid = expectation_step(e["path"])
            schema = outputs.get(sid)
            if not schema:
                kept.append(e)
                continue
            parts = e["path"].split(".")[1:]
            node, fixed, ok = schema, [], True
            for p in parts:
                props = (node or {}).get("properties") if isinstance(node, dict) else None
                if not props:
                    fixed.append(p)
                    node = None
                    continue
                if p in props:
                    fixed.append(p)
                    node = props[p]
                    continue
                cands = [k for k in props if _words(p) <= _words(k) or _words(k) <= _words(p)]
                if len(cands) == 1:
                    fixed.append(cands[0])
                    node = props[cands[0]]
                    continue
                ok = False
                break
            if not ok:
                notes.append(f"{sc['name']}: dropped '{e['path']}' — the step does not return that field")
                continue
            new_path = ".".join([e["path"].split(".")[0]] + fixed)
            if new_path != e["path"]:
                notes.append(f"{sc['name']}: '{e['path']}' → '{new_path}'")
                e = {**e, "path": new_path}
            kept.append(e)
        sc["expectations"] = kept
    return notes


async def run_scenario(ctx: PipelineContext, name: str, scenario: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.workflow_engine import dry_run, engine, failures, structured_output
    from app.services.workflow_engine.step_runners import _MISSING, _lookup, blocked_categories

    definition = _definition(ctx)
    exec_id = f"dryrun-{uuid.uuid4().hex[:12]}"
    out: Dict[str, Any] = {"name": scenario["name"], "execution_id": exec_id, "passed": False, "problems": [],
                           "failed_steps": [], "warnings": [], "transient_problems": [], "transient_steps": [],
                           "hard_problems": [], "inconclusive": False, "expectation_misses": [], "steps_run": 0,
                           "steps_completed": 0, "unreached": 0}
    records = (getattr(ctx.workflow_spec, "provisioned_agents", None) or {}) if getattr(ctx, "workflow_spec", None) \
        else {}
    # Planner runs know each step's agent record; builder runs pass agent id -> connector ids.
    by_agent = ctx.metadata.get("agents_with_connectors") or {}
    for s in definition.steps:
        if getattr(s.type, "value", s.type) != "agent":
            continue
        if (records.get(s.id) or {}).get("connectors") or by_agent.get((s.config or {}).get("agent_id")):
            out["warnings"].append(f"Step '{s.id}' uses live connectors — they were not stubbed.")
    try:
        with dry_run.enabled():
            run = await engine.execute_workflow(name, scenario["input"], execution_id=exec_id, wait_for_result=True)
    except Exception as exc:  # noqa: BLE001
        msg = f"The run crashed: {type(exc).__name__}: {str(exc)[:400]}"
        if failures.is_transient(exc):
            out["transient_problems"].append(msg)
            out["inconclusive"] = True
        else:
            out["problems"].append(msg)
            out["hard_problems"].append(msg)
        return out
    types = {s.id: s for s in definition.steps}
    completed = set()
    blocks: List[Dict[str, Any]] = []
    for r in run.step_results:
        out["steps_run"] += 1
        step = types.get(r.step_id)
        if r.status == "completed":
            completed.add(r.step_id)
            out["steps_completed"] += 1
            schema = (step.config or {}).get("output_schema") if step is not None else None
            for p in structured_output.problems(r.output, schema, limit=3) if schema else []:
                out["problems"].append(f"Step '{r.step_id}' output: {p}")
                out["hard_problems"].append(p)
        elif r.status == "failed":
            stype = getattr(step.type, "value", None) if step is not None else None
            msg = f"Step '{r.step_id}' failed: {str(r.error or '')[:400]}"
            cats = blocked_categories(r.error)
            if cats:
                blocks.append({"step_id": r.step_id, "categories": cats})
            if failures.is_transient(r.error, stype):
                out["transient_problems"].append(msg)
                out["transient_steps"].append(r.step_id)
            else:
                out["problems"].append(msg)
                out["hard_problems"].append(msg)
                out["failed_steps"].append(r.step_id)
    status = getattr(run.status, "value", run.status)
    if status != "COMPLETED" and not out["transient_problems"]:
        msg = f"the run ended {status}"
        out["problems"].append(msg)
        out["hard_problems"].append(msg)
    for e in scenario.get("expectations") or []:
        sid = expectation_step(e["path"])
        if sid not in completed:
            out["unreached"] += 1
            continue
        actual = _lookup(e["path"], run.variables or {})
        why = _compare(actual, e, _MISSING)
        if why:
            out["expectation_misses"].append({"path": e["path"], "expectation": e, "why": why,
                                              "actual": None if actual is _MISSING else actual})
    if blocks:
        out["guardrail_blocks"] = blocks
    out["inconclusive"] = bool(out["transient_problems"]) and not out["hard_problems"]
    out["passed"] = not out["problems"] and not out["transient_problems"] and not out["expectation_misses"]
    return out


async def review_expectations(ctx: PipelineContext, parent: str, round_no: int, scenarios: List[Dict[str, Any]],
                              outcomes: List[Dict[str, Any]]) -> List[str]:
    """Corrects expectations a clean run proved wrong. Returns notes."""
    cases = []
    by_name = {s["name"]: s for s in scenarios}
    for o in outcomes:
        if o["expectation_misses"] and not o["problems"] and not o["transient_problems"]:
            sc = by_name.get(o["name"]) or {}
            cases.append({"scenario": o["name"], "description": sc.get("description"), "input": sc.get("input"),
                          "misses": [{"path": m["path"], "expectation": m["expectation"], "actual": m["actual"]}
                                     for m in o["expectation_misses"]]})
    if not cases:
        return []
    emit_sublayer(ctx, parent, f"review:{round_no}", "active", label="Review the failed expectations")
    try:
        raw = await decide(ctx.client, _settings().ORCHESTRATOR_MODEL, EXPECTATION_REVIEW_SYSTEM,
                           json.dumps(cases, ensure_ascii=False, default=str)[:24000], phase="expectation_review",
                           temperature=0)
        data = parse_json(raw) or {}
    except Exception as exc:  # noqa: BLE001
        logger.info("expectation review failed: %s", exc)
        emit_sublayer(ctx, parent, f"review:{round_no}", "failed", error=str(exc)[:300])
        return []
    notes = []
    misses = {(o["name"], m["path"]): (o, m) for o in outcomes for m in o["expectation_misses"]}
    for v in data.get("verdicts") or [] if isinstance(data, dict) else []:
        if not isinstance(v, dict) or v.get("verdict") != "workflow":
            continue
        key = (v.get("scenario"), v.get("path"))
        if key not in misses:
            continue
        o, m = misses[key]
        sc = by_name.get(o["name"])
        for e in sc.get("expectations") or []:
            if e["path"] == m["path"]:
                for k in _OPS:
                    e.pop(k, None)
                e["equals"] = m["actual"]
                e["note"] = "(expectation corrected after review)"
        o["expectation_misses"].remove(m)
        notes.append(f"{o['name']}: {m['path']} — expectation corrected after review ({str(v.get('why') or '')[:200]})")
        if not o["expectation_misses"] and not o["problems"] and not o["transient_problems"]:
            o["passed"] = True
    emit_sublayer(ctx, parent, f"review:{round_no}", "completed", summary=f"{len(notes)} expectation(s) corrected")
    return notes


async def relax_blocking_guardrails(ctx: PipelineContext, parent: str, round_no: int,
                                    failed: List[Dict[str, Any]]) -> List[str]:
    from app.services import agent_service

    created = {i.get("ref") for i in plan_control.created(ctx) if i.get("kind") == "agent"}
    definition = _definition(ctx)
    agents = {s.id: (s.config or {}).get("agent_id") for s in definition.steps}
    todo: Dict[str, set] = {}
    for o in failed:
        for b in o.get("guardrail_blocks") or []:
            agent_id = agents.get(b["step_id"])
            cats = set(b.get("categories") or []) & RELAXABLE_CATEGORIES
            if agent_id in created and cats:
                todo.setdefault(agent_id, set()).update(cats)
    notes = []
    for agent_id, cats in todo.items():
        try:
            agent = await agent_service.get_agent(ctx.client, agent_id)
            guardrails = copy.deepcopy(agent.get("guardrails") or [])
            changed = False
            for g in guardrails:
                for key in ("moderation_llm_v2", "moderation_llm_v1"):
                    cfg = g.get(key) if isinstance(g, dict) else None
                    if isinstance(cfg, dict):
                        th = cfg.setdefault("custom_category_thresholds", {})
                        for c in cats:
                            th[c] = 1.0
                        changed = True
            if changed:
                await agent_service.update_agent(ctx.client, agent_id, {"guardrails": guardrails})
                notes.append(f"Relaxed {', '.join(sorted(cats))} on agent {agent_id} — it describes this "
                             f"workflow's own data.")
        except Exception as exc:  # noqa: BLE001
            logger.warning("guardrail relax on %s failed: %s", agent_id, exc)
    if notes:
        emit_sublayer(ctx, parent, f"relax:{round_no}", "completed", label="Relax data guardrails",
                      summary="; ".join(notes)[:500])
    return notes


class _SubSink:
    """Turns a nested revision run's events into sublayers of the parent layer."""

    def __init__(self, ctx: PipelineContext, parent: str, prefix: str) -> None:
        self.ctx, self.parent, self.prefix = ctx, parent, prefix

    def put_nowait(self, ev: Any) -> None:
        event = getattr(ev, "event", None)
        data = getattr(ev, "data", None) or {}
        try:
            if event == "layer" and isinstance(data, dict) and data.get("name"):
                emit_sublayer(self.ctx, self.parent, f"{self.prefix}:{data['name']}", data.get("state") or "active",
                              label=data.get("name"), summary=data.get("summary"), error=data.get("error"),
                              ms=data.get("ms"))
            elif event == "fix_plan" and isinstance(data, dict):
                emit_sublayer(self.ctx, self.parent, f"{self.prefix}:plan", "active", label="Repair plan",
                              detail="; ".join(str(i.get("title") or i.get("id")) for i in data.get("items") or []))
            elif event == "status" and isinstance(data, dict) and data.get("message"):
                emit_sublayer(self.ctx, self.parent, f"{self.prefix}:status", "active", detail=data["message"])
        except Exception:  # noqa: BLE001
            pass


def design_problems(outcome: Dict[str, Any]) -> List[str]:
    return list(outcome.get("hard_problems") or []) + [f"{m['path']}: {m['why']}" for m in
                                                        outcome.get("expectation_misses") or []]


def _instruction(failed: List[Dict[str, Any]]) -> str:
    lines = ["A dry run of this workflow failed. Fix only the causes of these failures — the step, its prompt, its "
             "arguments or its activity code. Do not change steps that worked, do not add steps to produce a field a "
             "test expects, and leave an expectation that is itself wrong alone.", ""]
    for o in failed:
        probs = design_problems(o)
        if probs:
            lines.append(f"Scenario '{o['name']}':")
            lines += [f"- {p}" for p in probs[:6]]
    return "\n".join(lines)[:3900]


def _record_versions(ctx: PipelineContext, revision: Dict[str, Any]) -> None:
    plan = revision.get("plan") if isinstance(revision.get("plan"), dict) else {}
    for fix in list(revision.get("code_fixes") or []) + list(plan.get("code_fixes") or []):
        if isinstance(fix, dict) and fix.get("tool_id") and fix.get("created"):
            plan_control.record_created(ctx, "activity", fix["tool_id"], fix.get("tool_name") or "",
                                        version=fix.get("version"))


async def repair(ctx: PipelineContext, name: str, parent: str, round_no: int,
                 failed: List[Dict[str, Any]]) -> Dict[str, Any]:
    from app.services import workflow_revision_service as revisions
    from app.services.workflow_engine import engine

    emit_sublayer(ctx, parent, f"repair:{round_no}", "active", label=f"Repair {round_no}")
    rev = None
    last_error = ""
    for _ in range(PROPOSE_ATTEMPTS):
        try:
            rev = await revisions.propose(ctx.client, name, _instruction(failed), origin="planner",
                                          execution_id=failed[0].get("execution_id") if failed else None,
                                          event_queue=_SubSink(ctx, parent, f"repair{round_no}"))
            break
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)[:400]
    if not rev:
        emit_sublayer(ctx, parent, f"repair:{round_no}", "failed", error=last_error or "no repair was proposed")
        return {"applied": False, "error": last_error}
    confirm: Optional[Callable[..., Any]] = ctx.metadata.get(CONFIRM_REPAIR_KEY)
    if confirm is not None:
        # The builder's callback (runs.runners.workflow_verify) is confirm(fix_summary, fix_items, scenario_failures).
        plan = rev.get("plan") if isinstance(rev.get("plan"), dict) else {}
        items = list(plan.get("items") or rev.get("operations") or rev.get("code_fixes") or [])
        failures = [{"name": o.get("name"), "problems": design_problems(o)[:6]} for o in failed]
        ok = confirm(str(rev.get("summary") or ""), items, failures)
        ok = await ok if asyncio.iscoroutine(ok) else ok
        if not ok:
            emit_sublayer(ctx, parent, f"repair:{round_no}", "skipped", summary="declined")
            return {"applied": False, "declined": True}
    await asyncio.to_thread(revisions.apply, name, rev["id"] if "id" in rev else rev.get("revision_id"))
    _record_versions(ctx, rev)
    _set_definition(ctx, await asyncio.to_thread(engine.get_workflow, name))
    emit_sublayer(ctx, parent, f"repair:{round_no}", "completed", summary=str(rev.get("summary") or "")[:300])
    return {"applied": True, "revision_id": rev.get("id") or rev.get("revision_id"), "summary": rev.get("summary"),
            "code_fixes": rev.get("code_fixes") or []}


def _score(outcomes: List[Dict[str, Any]]) -> Tuple[int, int, int, int]:
    return (sum(1 for o in outcomes if o["passed"]),
            -sum(1 for o in outcomes if design_problems(o)),
            sum(o["steps_completed"] for o in outcomes),
            -sum(len(design_problems(o)) for o in outcomes))


def _errors(definition: Any) -> int:
    from app.services.workflow_engine.validation import validate_workflow

    return sum(1 for i in validate_workflow(definition).issues if i.severity == "error")


async def _restore(ctx: PipelineContext, snapshot: Dict[str, Any]) -> None:
    from app.services.workflow_engine import engine
    from app.services.workflow_engine.models import WorkflowDefinition

    d = WorkflowDefinition.model_validate(snapshot)
    await asyncio.to_thread(engine.save_workflow, d)
    _set_definition(ctx, d)


async def run_verification(ctx: PipelineContext, parent: str = "workflow_dry_run") -> Dict[str, Any]:
    s = _settings()
    scenarios = ctx.metadata.get(SCENARIOS_KEY) or []
    definition = _definition(ctx)
    if definition is None or not scenarios:
        return {}
    name = definition.name
    max_rounds = int(getattr(s, "WORKFLOW_DRY_RUN_REPAIRS", 2) or 0) + 1
    retries = int(getattr(s, "WORKFLOW_DRY_RUN_TRANSIENT_RETRIES", 2) or 0)
    gate = asyncio.Semaphore(SCENARIO_CONCURRENCY)
    best: Optional[Tuple[Tuple[int, int, int, int], Dict[str, Any], List[Dict[str, Any]]]] = None
    notes: List[str] = []
    rounds = rolled_back = 0
    outcomes: List[Dict[str, Any]] = []

    async def one(sc: Dict[str, Any]) -> Dict[str, Any]:
        async with gate:
            o = await run_scenario(ctx, name, sc)
            for attempt in range(1, retries + 1):
                if not o["inconclusive"]:
                    break
                await asyncio.sleep(min(20.0, TRANSIENT_WAIT * attempt))
                o = await run_scenario(ctx, name, sc)
            return o

    for round_no in range(max_rounds):
        rounds = round_no + 1
        notes += check_expectation_paths(_definition(ctx), _catalog(ctx), scenarios)
        emit_sublayer(ctx, parent, f"round:{round_no}", "active", label=f"Run {len(scenarios)} scenario(s)")
        outcomes = list(await asyncio.gather(*(one(sc) for sc in scenarios)))
        notes += await review_expectations(ctx, parent, round_no, scenarios, outcomes)
        score = _score(outcomes)
        emit_sublayer(ctx, parent, f"round:{round_no}", "completed",
                      summary=f"{score[0]} of {len(outcomes)} pass")
        if best is None or score > best[0]:
            best = (score, _definition(ctx).model_dump(mode="json"), outcomes)
        elif round_no > 0:
            await _restore(ctx, best[1])
            outcomes = best[2]
            rolled_back += 1
            notes.append(f"Repair {round_no} undone — it did not improve the test results")
            break
        failed = [o for o in outcomes if not o["passed"]]
        if not failed or round_no == max_rounds - 1:
            break
        if not any(design_problems(o) for o in failed):
            notes.append("Only transient failures remain — the model service did not answer; nothing to repair.")
            break
        relaxed = await relax_blocking_guardrails(ctx, parent, round_no, failed)
        if relaxed:
            notes += relaxed
            continue
        before = _errors(_definition(ctx))
        snapshot = _definition(ctx).model_dump(mode="json")
        result = await repair(ctx, name, parent, round_no + 1, [o for o in failed if design_problems(o)])
        if not result.get("applied"):
            break
        if _errors(_definition(ctx)) > before:
            await _restore(ctx, snapshot)
            rolled_back += 1
            notes.append(f"Repair {round_no + 1} undone — it added validation errors")
            break
    inconclusive = sum(1 for o in outcomes if o["inconclusive"])
    result = {"passed": bool(outcomes) and all(o["passed"] for o in outcomes), "scenarios": outcomes,
              "rounds": rounds, "inconclusive": inconclusive, "rolled_back": rolled_back,
              "expectation_notes": notes, "total": len(outcomes),
              "passed_count": sum(1 for o in outcomes if o["passed"])}
    ctx.metadata[RESULT_KEY] = result
    ctx.emit("dry_run", result)
    return result


class WorkflowDryRunLayer(WorkflowStepLayer):
    name = "workflow_dry_run"
    label = "Dry-run the scenarios"
    detail = "Run every scenario end to end and repair what fails."

    def should_run(self, ctx: Any) -> bool:
        return bool(getattr(_settings(), "WORKFLOW_DRY_RUN", True)) and _definition(ctx) is not None \
            and bool(ctx.metadata.get(SCENARIOS_KEY)) and super().should_run(ctx)

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.layers.workflow.finalize_layers import VALIDATION_FAILED_KEY

        if ctx.metadata.get(VALIDATION_FAILED_KEY):
            ctx.set_layer_summary(self.name, "Skipped — the workflow has validation errors.")
            return await next(ctx)
        ctx.emit("status", {"message": "Dry-running the workflow on its scenarios…"})
        r = await run_verification(ctx, self.name)
        if r:
            summary = f"{r['passed_count']} of {r['total']} scenario(s) pass"
            if r["rounds"] > 1:
                summary += f" after {r['rounds'] - 1} repair(s)"
            if r["rolled_back"]:
                summary += f"; {r['rolled_back']} repair(s) undone"
            if r["inconclusive"]:
                summary += f"; {r['inconclusive']} could not be completed because the model service did not answer"
            ctx.set_layer_summary(self.name, summary)
        return await next(ctx)
