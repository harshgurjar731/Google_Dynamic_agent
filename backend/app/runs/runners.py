"""Adapters that run the existing creation pipelines as background runs.

Each builds the same context as the pipeline's streaming endpoint, points the event
queue at the run and returns a ``RunOutcome``. The pipelines themselves are unchanged.
Synthesis is framed as a one-layer pipeline so the UI draws every run kind the same way.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from app.core.context import PipelineContext
from app.runs.manager import LiveRun, RunOutcome

logger = logging.getLogger(__name__)


def _noun(purpose: str) -> str:
    return "activity" if purpose == "activity" else "tool"


def _emit_pipeline(run: LiveRun, layers: List[Dict[str, Any]]) -> None:
    run.emit("pipeline", {"layers": [{"hidden": False, "detail": None, **l} for l in layers]})


def _layer(run: LiveRun, name: str, state: str, t0: Optional[float] = None, summary: Optional[str] = None,
           error: Optional[str] = None, label: Optional[str] = None) -> None:
    data: Dict[str, Any] = {"name": name, "state": state}
    if label:
        data["label"] = label
    if t0 is not None:
        data["ms"] = int((time.monotonic() - t0) * 1000)
    if summary:
        data["summary"] = summary
    if error:
        data["error"] = error
    run.emit("layer", data)


def _prerequisites_stop(ctx: PipelineContext, result: Optional[Dict[str, Any]] = None) -> Optional[RunOutcome]:
    from app.build_prereqs.layer import STOPPED_KEY

    if not ctx.metadata.get(STOPPED_KEY):
        return None
    info = ctx.metadata.get("build_prerequisites") or {}
    items = [{k: v for k, v in (it or {}).items() if k != "value"} for it in info.get("items") or []]
    out = dict(result or {})
    out["prerequisites"] = {"stopped": True, "items": items}
    return RunOutcome(status="cancelled", result=out, error=ctx.error)


# --------------------------------------------------------------------------- workflow plan
async def workflow_plan(run: LiveRun, client: Any, goal: str,
                        process_knowledge: Optional[Dict[str, Any]] = None) -> RunOutcome:
    from app.layers import workflow_pipeline
    from app.layers.workflow import plan_control

    ctx = PipelineContext(query=goal, stream=True, client=client, process_request=process_knowledge)
    ctx.event_queue = run
    try:
        await workflow_pipeline.execute(ctx)
    except asyncio.CancelledError:
        try:
            await asyncio.shield(plan_control.reclaim_unused(ctx, "the plan was cancelled"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not reclaim what the cancelled plan created: %s", exc)
        raise
    spec = ctx.workflow_spec
    name = getattr(spec, "workflow_name", None) if spec is not None else None
    result: Dict[str, Any] = {"workflow_name": name,
                              "registry_workflow_id": getattr(spec, "registry_workflow_id", None) if spec else None,
                              "created": plan_control.created(ctx)}
    dry = ctx.metadata.get("dry_run")
    if isinstance(dry, dict):
        result["verified"] = bool(dry.get("passed"))
    elif ctx.metadata.get("dry_run_skipped"):
        result["not_verified_reason"] = ctx.metadata.get("dry_run_skipped")
    if ctx.metadata.get(plan_control.ROLLED_BACK_KEY):
        return RunOutcome(status="cancelled", result=result, error=ctx.error)
    stop = _prerequisites_stop(ctx, result)
    if stop is not None:
        return stop
    if ctx.error or ctx.metadata.get("fatal_error"):
        if not plan_control.saved_workflow(plan_control.created(ctx)):
            try:
                await plan_control.reclaim_unused(ctx, "the plan failed before saving its workflow")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not reclaim what the failed plan created: %s", exc)
        return RunOutcome(status="failed", result=result, error=ctx.error or "The plan did not finish.")
    return RunOutcome(result=result)


async def workflow_refine(run: LiveRun, client: Any, workflow_name: str, instruction: str = "",
                          focus_step_ids: Optional[List[str]] = None, origin: str = "editor",
                          execution_id: Optional[str] = None) -> RunOutcome:
    from app.services import workflow_revision_service as revisions

    try:
        rev = await revisions.propose(client, workflow_name, instruction, focus_step_ids=focus_step_ids,
                                      origin=origin, execution_id=execution_id, event_queue=run)
    except revisions.RevisionError as exc:
        return RunOutcome(status="failed", error=exc.message)
    return RunOutcome(result={"workflow_name": workflow_name, "revision_id": (rev or {}).get("id"),
                              "revision_status": (rev or {}).get("status")})


async def _agents_with_connectors(client: Any, definition: Any) -> Dict[str, Any]:
    """Agent id -> connector ids, for the steps of the definition (dry runs stub connectors)."""
    from app.services import agent_service

    out: Dict[str, Any] = {}
    for step in getattr(definition, "steps", []) or []:
        agent_id = (step.config or {}).get("agent_id")
        if not agent_id or agent_id in out:
            continue
        try:
            agent = await agent_service.get_agent(client, agent_id)
        except Exception:  # noqa: BLE001
            continue
        connectors = (agent or {}).get("connector_ids") or (agent or {}).get("connectors") or []
        if connectors:
            out[agent_id] = connectors
    return out


async def workflow_verify(run: LiveRun, client: Any, workflow_name: str) -> RunOutcome:
    from app.core.specs import WorkflowSpec
    from app.layers.workflow import verify_layers
    from app.services.workflow_engine import engine

    definition = await asyncio.to_thread(engine.get_workflow, workflow_name)
    if definition is None:
        return RunOutcome(status="failed", error=f"Workflow '{workflow_name}' not found — save it first.")
    ctx = PipelineContext(query=definition.description or workflow_name, stream=True, client=client)
    ctx.event_queue = run
    ctx.workflow_spec = WorkflowSpec(goal=definition.description or workflow_name, workflow_name=workflow_name,
                                     description=definition.description,
                                     definition=definition.model_dump(mode="json"))
    # The Verify layers read the definition from ctx.metadata (finalize_layers._DEFINITION_KEY).
    verify_layers._set_definition(ctx, definition)
    ctx.metadata["agents_with_connectors"] = await _agents_with_connectors(client, definition)

    async def confirm(fix_summary: str, fix_items: List[Any], scenario_failures: List[Any]) -> bool:
        n = len(scenario_failures or [])
        answer = await run.ask("verify_repair", {"title": f"Apply the fix for {n} failed scenario(s)?",
                                                 "fix_summary": fix_summary, "fix_items": fix_items,
                                                 "scenario_failures": scenario_failures},
                               options=["apply_fix", "skip_fix"], default="apply_fix")
        return answer.get("choice") == "apply_fix"

    ctx.metadata[verify_layers.CONFIRM_REPAIR_KEY] = confirm
    design, dry = verify_layers.ScenarioDesignLayer(), verify_layers.WorkflowDryRunLayer()
    _emit_pipeline(run, [design.describe(), dry.describe()])

    async def _end(c: PipelineContext) -> PipelineContext:
        return c

    for layer in (design, dry):
        t0 = time.monotonic()
        _layer(run, layer.name, "active")
        try:
            await layer.process(ctx, _end)
        except Exception as exc:  # noqa: BLE001
            _layer(run, layer.name, "failed", t0, error=str(exc))
            return RunOutcome(status="failed", error=str(exc))
        _layer(run, layer.name, "failed" if ctx.error else "completed", t0, summary=ctx.layer_summary(layer.name),
               error=ctx.error)
        if ctx.error:
            return RunOutcome(status="failed", error=ctx.error)
    result = ctx.metadata.get(verify_layers.RESULT_KEY) or {}
    scenarios = result.get("scenarios") or []
    return RunOutcome(result={"workflow_name": workflow_name, "passed": bool(result.get("passed")),
                              "scenarios": len(scenarios),
                              "scenarios_passed": sum(1 for s in scenarios if (s or {}).get("passed")),
                              # rolled_back is a count (verify_layers.run_verification).
                              "repairs_applied": max(0, int(result.get("rounds") or 0) - 1
                                                     - int(result.get("rolled_back") or 0))})


# --------------------------------------------------------------------------- agents
async def agent_evaluate(run: LiveRun, client: Any, agent_id: str) -> RunOutcome:
    from app.core.specs import AgentSpec
    from app.layers.agent import verification_layers
    from app.services import agent_service

    try:
        agent = await agent_service.get_agent(client, agent_id)
    except Exception as exc:  # noqa: BLE001
        return RunOutcome(status="failed", error=f"Agent '{agent_id}' could not be loaded: {exc}")
    if not agent:
        return RunOutcome(status="failed", error=f"Agent '{agent_id}' not found.")
    ctx = PipelineContext(query=agent.get("description") or agent.get("name") or "", stream=True, client=client)
    ctx.event_queue = run
    ctx.created_agent_id = agent_id
    ctx.agent_config = agent
    ctx.agent_spec = AgentSpec(agent_name=agent.get("name"), description=agent.get("description"),
                               tier=agent.get("tier"), model=agent.get("model"),
                               tools=agent.get("tools"), document_library_ids=agent.get("document_library_ids"))
    # The evaluation revises from the agent's current instructions (AgentSpec.agent_instructions).
    ctx.agent_spec.agent_instructions = agent.get("instructions")

    async def confirm(current: str, revised: str, changes: Any) -> bool:
        answer = await run.ask("revise_instructions", {"title": "Apply the revised instructions?", "current": current,
                                                       "revised": revised, "changes": changes},
                               options=["apply_revision", "keep_instructions"], default="apply_revision")
        return answer.get("choice") == "apply_revision"

    ctx.metadata[verification_layers.CONFIRM_REVISION_KEY] = confirm
    layer = verification_layers.AgentEvaluationLayer()
    _emit_pipeline(run, [layer.describe()])
    t0 = time.monotonic()
    _layer(run, layer.name, "active")

    async def _end(c: PipelineContext) -> PipelineContext:
        return c

    try:
        await layer.process(ctx, _end)
    except Exception as exc:  # noqa: BLE001
        _layer(run, layer.name, "failed", t0, error=str(exc))
        return RunOutcome(status="failed", error=str(exc))
    _layer(run, layer.name, "failed" if ctx.error else "completed", t0, summary=ctx.layer_summary(layer.name))
    if ctx.error:
        return RunOutcome(status="failed", error=ctx.error)
    return RunOutcome(result={"agent_id": agent_id, **(ctx.metadata.get("agent_evaluation") or {})})


async def agent(run: LiveRun, client: Any, query: str, agent_id: Optional[str] = None,
                conversation_id: Optional[str] = None, tier: Optional[str] = None,
                image_base64: Optional[str] = None, image_mime: Optional[str] = None,
                process_knowledge: Optional[Dict[str, Any]] = None) -> RunOutcome:
    from app.layers import chat_pipeline
    from app.services.orchestrator_service import _build_context

    ctx = _build_context(client, query, agent_id=agent_id, conversation_id=conversation_id, tier=tier,
                         image_base64=image_base64, image_mime=image_mime, process_knowledge=process_knowledge,
                         stream=True)
    ctx.event_queue = run
    await chat_pipeline.execute(ctx)
    result = {"agent_id": ctx.created_agent_id or ctx.agent_id,
              "agent_name": (ctx.agent_config or {}).get("name") or ctx.agent_spec.agent_name,
              "conversation_id": ctx.conversation_id}
    stop = _prerequisites_stop(ctx, result)
    if stop is not None:
        return stop
    if ctx.error:
        return RunOutcome(status="failed", result=result, error=ctx.error)
    return RunOutcome(result=result)


# --------------------------------------------------------------------------- synthesis
_RELAY_BUILD_STAGES = ("verify", "arbitrate", "test_plan", "review", "done")


def _relay(run: LiveRun):
    def on_event(event: Any) -> None:
        if not isinstance(event, dict):
            return
        stage = event.get("stage") or event.get("type")
        message = event.get("message") or event.get("detail")
        if not message:
            return
        if stage == "build" and event.get("build_stage") not in _RELAY_BUILD_STAGES:
            return
        run.emit("status", {"message": str(message)[:500], "stage": stage})

    return on_event


async def _synthesise_in_place(ctx: PipelineContext, task: str, placement: Dict[str, Any], relay: Any,
                               code_check: Any = None, guidance: Optional[str] = None) -> Dict[str, Any]:
    from app.core.specs import CodeNeed
    from app.layers.codegen import resolve_code_need
    from app.services.workflow_engine import builder_context
    from app.services.workflow_engine.models import WorkflowDefinition

    definition = placement.get("definition")
    if isinstance(definition, dict):
        # The route's model defaults to {} when the builder sent no definition.
        definition = WorkflowDefinition(**definition) if definition else None
    upstream: List[Dict[str, Any]] = []
    downstream: List[Dict[str, Any]] = []
    if definition is not None:
        after = placement.get("after_step_id") or placement.get("after") or None
        if isinstance(after, str):
            after = [after]  # step_neighbours takes an iterable of step ids
        upstream, downstream = builder_context.step_neighbours(
            definition,
            # The route's Placement model names them after_step_id / before_step_ids.
            after=after,
            before=placement.get("before_step_ids") or placement.get("before") or (),
            step_id=placement.get("step_id"))
    need = CodeNeed(purpose="activity", origin="workflow", intent=task, upstream=upstream, downstream=downstream,
                    guidance=guidance)
    res = await resolve_code_need(need, client=ctx.client, on_event=relay, code_check=code_check)
    status = getattr(res, "status", None) or (res or {}).get("status")
    get = (lambda k: getattr(res, k, None)) if not isinstance(res, dict) else res.get
    out = {"status": status, "tool_name": get("tool_name"), "name": get("tool_name") or get("name"),
           "version": get("version"), "tool_id": get("tool_id"), "message": get("message"),
           "issues": get("issues") or [], "reused": bool(get("reused")), "output_schema": get("output_schema")}
    if get("reason"):
        out["reason"] = get("reason")
    return out


async def synthesis(run: LiveRun, task: str, purpose: str = "tool",
                    placement: Optional[Dict[str, Any]] = None) -> RunOutcome:
    from app.build_prereqs.layer import BuildPrerequisitesLayer
    from app.dependencies import get_ai_client
    from app.services import tool_registry
    from app.services.tool_resolver import tool_resolver

    noun = _noun(purpose)
    client = get_ai_client()
    prereq = BuildPrerequisitesLayer("tool")
    build_name = f"synthesise_{noun}"
    _emit_pipeline(run, [prereq.describe(), {"name": build_name, "label": f"Synthesise the {noun}"}])
    ctx = PipelineContext(query=task, stream=True, client=client)
    ctx.event_queue = run
    ctx.metadata["synthesis_purpose"] = purpose

    async def _end(c: PipelineContext) -> PipelineContext:
        return c

    t0 = time.monotonic()
    _layer(run, prereq.name, "active")
    try:
        await prereq.process(ctx, _end)
    except Exception as exc:  # noqa: BLE001
        _layer(run, prereq.name, "failed", t0, error=str(exc))
        return RunOutcome(status="cancelled", error=str(exc))
    _layer(run, prereq.name, "completed", t0, summary=ctx.layer_summary(prereq.name))
    stop = _prerequisites_stop(ctx)
    if stop is not None:
        _layer(run, build_name, "skipped")
        return stop

    guidance = (ctx.metadata.get("build_prerequisites") or {}).get("guidance")
    code_check = ctx.metadata.get("code_check")
    relay = _relay(run)
    t1 = time.monotonic()
    _layer(run, build_name, "active")
    try:
        if purpose == "activity" and placement:
            result = await _synthesise_in_place(ctx, task, placement, relay, code_check, guidance)
        else:
            result = await tool_resolver.synthesize_from_task(task, purpose, on_event=relay, guidance=guidance,
                                                              code_check=code_check)
    except Exception as exc:  # noqa: BLE001
        _layer(run, build_name, "failed", t1, error=str(exc))
        raise
    result = result if isinstance(result, dict) else {"status": "failed", "message": str(result)}
    run.emit("synthesis_result", result)
    try:
        await tool_registry.refresh_dynamic_tools()
    except Exception as exc:  # noqa: BLE001
        logger.debug("dynamic tools not refreshed: %s", exc)
    status = result.get("status")
    if status in ("failed", "error", "blocked"):
        _layer(run, build_name, "failed", t1, error=result.get("message"))
        if result.get("reason") == "prerequisites":
            return RunOutcome(status="cancelled", result=result, error=result.get("message"))
        return RunOutcome(status="failed", result=result, error=result.get("message") or f"The {noun} was not built.")
    _layer(run, build_name, "completed", t1, summary=result.get("message"))
    return RunOutcome(result=result)


async def rebuild(run: LiveRun, tool_id: str, name: str, purpose: str = "tool", error: str = "",
                  comment: str = "", failing_input: Any = None, expected_output: Any = None,
                  update_workflows: bool = True) -> RunOutcome:
    from app.services import code_rebuild

    noun = _noun(purpose)
    layer_name = f"rebuild_{noun}"
    _emit_pipeline(run, [{"name": layer_name, "label": f"Rebuild the {noun}"}])
    t0 = time.monotonic()
    _layer(run, layer_name, "active")
    try:
        result = await code_rebuild.rebuild_from_failure(tool_id, error, comment=comment, failing_input=failing_input,
                                                         expected_output=expected_output, on_event=_relay(run),
                                                         update_workflows=update_workflows)
    except code_rebuild.RebuildError as exc:
        _layer(run, layer_name, "failed", t0, error=str(exc))
        return RunOutcome(status="failed", error=str(exc))
    result = result if isinstance(result, dict) else {"status": "failed"}
    if result.get("status") in ("failed", "error", "blocked"):
        _layer(run, layer_name, "failed", t0, error=result.get("message"))
        return RunOutcome(status="failed", result=result, error=result.get("message") or f"{name} was not rebuilt.")
    _layer(run, layer_name, "completed", t0, summary=result.get("message"))
    return RunOutcome(result=result)
