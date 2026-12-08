"""The final workflow-planning layers: validate (with rewinds to the layer at fault), save,
compile, the user review loop, and registration in the workflow registry — plus the
verification-state helpers that decide whether a workflow is registered or kept as a
draft.

Google Cloud build: registration is ``providers.temporal.registry.register(...)`` (the
``workflow_registry`` upsert) followed by the registration wait — a poller on the task
queue newer than the publish, proof that a worker can run it (08_google_cloud/04). Events
carry ``registry_workflow_id`` and ``worker_deployment``.

Registering a workflow with unreachable steps or an unbound agent used to succeed and
then fail far from the cause; now it is saved but not registered. An unverified workflow
is never auto-accepted. The review re-reads the stored definition each loop, because the
user may rebuild activities or apply revisions while it waits.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.layers.workflow import plan_control
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)

VALIDATION_FAILED_KEY = "workflow_validation_failed"
ACCEPTED_KEY = "workflow_accepted_at_review"
DRAFT_KEY = "workflow_kept_as_draft"
_REVIEWED_HASH_KEY = "_workflow_reviewed_hash"
_DEFINITION_KEY = "_workflow_definition"
_AUTO_TESTS_KEY = "_workflow_review_auto_tests"
_PLANNER_BLOCKING = {"step.unreachable", "step.multiple_next"}


def _settings() -> Any:
    from app.config import settings

    return settings


# --------------------------------------------------------------------------- verification state
def _validation_errors(ctx: PipelineContext) -> int:
    return int(ctx.metadata.get("validation_error_count") or 0)


def verification_state(ctx: PipelineContext) -> Tuple[bool, str]:
    if ctx.metadata.get(VALIDATION_FAILED_KEY) or _validation_errors(ctx):
        return False, "it has validation errors"
    if not getattr(_settings(), "WORKFLOW_DRY_RUN", True):
        return True, ""
    try:
        from app.layers.workflow.verify_layers import RESULT_KEY
    except Exception:  # noqa: BLE001
        RESULT_KEY = "workflow_dry_run"  # noqa: N806
    result = ctx.metadata.get(RESULT_KEY) or {}
    if result.get("passed"):
        return True, ""
    total = int(result.get("total") or 0)
    ok = int(result.get("passed_count") or 0)
    inconclusive = int(result.get("inconclusive") or 0)
    why = f"{ok} of {total} test scenario(s) pass"
    if inconclusive:
        why += (f"; {inconclusive} could not be completed because the model service did not answer — not a fault "
                f"of the workflow")
    return False, why


def retest_worthwhile(ctx: PipelineContext) -> bool:
    if not getattr(_settings(), "WORKFLOW_DRY_RUN", True):
        return False
    try:
        from app.layers.workflow.verify_layers import RESULT_KEY
    except Exception:  # noqa: BLE001
        RESULT_KEY = "workflow_dry_run"  # noqa: N806
    result = ctx.metadata.get(RESULT_KEY)
    return not result or bool(result.get("inconclusive"))


# --------------------------------------------------------------------------- process coverage
def _process_coverage(ctx: PipelineContext, layer: str, step_ids: List[str]) -> List[Dict[str, Any]]:
    from app.process import context as pcontext, levels, pipeline as process_pipeline

    pc = process_pipeline.active(ctx)
    if not pc:
        return []
    controls = [c for c in pc.get("controls") or [] if isinstance(c, dict)]
    versioned = any(c.get("level") in levels.LEVELS for c in controls)
    mandatory = [c for c in controls if (c.get("level") == levels.BUSINESS if versioned else c.get("mandatory"))]
    if not mandatory:
        return []
    stages = [s for s in pc.get("stages") or [] if isinstance(s, dict)]
    stage_ref = {pcontext._ref("stage", s): s for s in stages}
    by_stage: Dict[str, List[str]] = {}
    present = set(step_ids)
    for c in ctx.workflow_spec.capabilities or []:
        if c.process_stage and c.id in present:
            by_stage.setdefault(c.process_stage, []).append(c.id)
    blocking = bool(getattr(_settings(), "PROCESS_COVERAGE_BLOCKING", True))
    issues: List[Dict[str, Any]] = []
    trace: List[Dict[str, Any]] = []
    for c in mandatory:
        cref = pcontext._ref("control", c)
        applies = {str(a) if str(a).startswith("stage:") else f"stage:{a}" for a in c.get("applies_to") or []}
        applies |= {ref for ref, s in stage_ref.items()
                    if c.get("id") in (s.get("controls") or []) or cref in (s.get("controls") or [])}
        steps = sorted({sid for ref in applies for sid in by_stage.get(ref, [])})
        trace.append({"control": cref, "description": c.get("description"), "stages": sorted(applies),
                      "steps": steps, "level": c.get("level")})
        if applies and not steps:
            noun = "Business control" if versioned else "Mandatory process control"
            issues.append({"severity": "error" if blocking else "warning", "code": "process_control_uncovered",
                           "message": f"{noun} '{c.get('id')}' ({c.get('description') or ''}) applies to stage(s) "
                                      f"{', '.join(sorted(applies))}, but no step performs them."})
        elif steps:
            process_pipeline.record(ctx, layer, [{"ref": cref, "how": "covered", "target": s} for s in steps])
    ctx.emit("process_traceability", {"controls": trace})
    return issues


def _issue_dict(i: Any) -> Dict[str, Any]:
    if isinstance(i, dict):
        return i
    dump = getattr(i, "model_dump", None)
    return dump() if callable(dump) else dict(vars(i))


def _definition(ctx: PipelineContext) -> Any:
    return ctx.metadata.get(_DEFINITION_KEY)


# --------------------------------------------------------------------------- validation
class WorkflowValidationLayer(WorkflowStepLayer):
    name = "workflow_validation"
    label = "Validate the workflow"
    detail = "Check the graph, the wiring, the rules and the process controls."

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.core import stages
        from app.layers.workflow import governance_checks, issue_owners
        from app.layers.workflow.topology_layer import normalise_graph
        from app.services.workflow_engine.models import WorkflowDefinition, WorkflowSource
        from app.services.workflow_engine.rule_validation import validate_with_rules

        spec = ctx.workflow_spec
        dag = spec.dag
        if not dag or not dag.get("steps"):
            ctx.emit("fatal_error", {"message": "No workflow was produced."})
            ctx.set_error("No workflow was produced.")
            return ctx
        ctx.emit("status", {"message": "Validating the workflow…"})
        deps = {c.id: list(c.depends_on or []) for c in spec.capabilities or []}
        for change in normalise_graph(dag["steps"], deps):
            logger.info("graph repair: %s", change)
        dag.setdefault("name", spec.workflow_name)
        try:
            definition = WorkflowDefinition(**{**dag, "name": dag.get("name") or spec.workflow_name},
                                            source=WorkflowSource.PLANNER)
        except Exception as exc:  # noqa: BLE001
            msg = f"The planned workflow is malformed: {str(exc)[:600]}"
            ctx.emit("fatal_error", {"message": msg})
            ctx.set_error(msg)
            return ctx
        ctx.metadata[_DEFINITION_KEY] = definition
        result = await validate_with_rules(definition, ctx.client, record=True)
        issues = [_issue_dict(i) for i in result.issues]
        ids = [s.id for s in definition.steps]
        issues += [i for i in ctx.metadata.get("contract_issues") or [] if isinstance(i, dict)]
        issues += [i for i in ctx.metadata.get("build_issues") or []
                   if isinstance(i, dict) and (not i.get("step_id") or i.get("step_id") in ids)]
        issues += _process_coverage(ctx, self.name, ids)
        try:
            issues += governance_checks.governance_issues(spec, definition)
            from app.knowledge import pipeline as knowledge_pipeline

            used = set(knowledge_pipeline.used_item_ids(ctx))
            applied = [i for i in knowledge_pipeline.items(ctx) if i.get("id") in used]
            conflicts = [x for c in spec.capabilities or [] if isinstance(c.archetype, dict)
                         for x in c.archetype.get("conflicts") or []]
            issues += governance_checks.guidance_compliance(spec, applied, conflicts)
        except Exception as exc:  # noqa: BLE001
            logger.warning("governance checks failed: %s", exc)
        blocking = [i for i in issues if i.get("severity") == "error" or i.get("code") in _PLANNER_BLOCKING]
        warnings = [i for i in issues if i not in blocking]
        ctx.metadata["validation_error_count"] = len(blocking)
        ctx.metadata["validation_issues"] = issues
        ctx.emit("validation", {"valid": not blocking, "error_count": len(blocking), "warning_count": len(warnings),
                                "issues": issues})
        if blocking:
            owners = issue_owners.by_owner(blocking)
            if stages.request_rewind(ctx, self.name, owners, reason=f"{len(blocking)} validation error(s)"):
                ctx.set_layer_summary(self.name, f"{len(blocking)} error(s) — going back to "
                                                 f"{', '.join(owners) or 'the planner'} to fix them")
                return ctx
            ctx.metadata[VALIDATION_FAILED_KEY] = True
            ctx.set_layer_summary(self.name, f"{len(blocking)} error(s), {len(warnings)} warning(s).")
        else:
            ctx.metadata.pop(VALIDATION_FAILED_KEY, None)
            ctx.set_layer_summary(self.name, f"Valid — {len(warnings)} warning(s).")
        return await next(ctx)


# --------------------------------------------------------------------------- persistence
class WorkflowPersistenceLayer(WorkflowStepLayer):
    name = "workflow_persistence"
    label = "Save the workflow"
    detail = "Store the workflow and prepare its document inputs."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and _definition(ctx) is not None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.services.workflow_engine import engine

        spec = ctx.workflow_spec
        definition = _definition(ctx)
        name = definition.name
        try:
            previous = await asyncio.to_thread(engine.get_workflow, name)
        except Exception:  # noqa: BLE001
            previous = None
        await asyncio.to_thread(engine.save_workflow, definition)
        plan_control.record_created(ctx, "workflow", name, name,
                                    previous=previous.model_dump(mode="json") if previous is not None else None)
        try:
            from app.workflow_inputs import documents, schema as input_schema

            if input_schema.file_fields(definition):
                for lib in await documents.ensure_all(definition) or []:
                    if lib.get("created"):
                        plan_control.record_created(ctx, "library", lib.get("library_id"), lib.get("field") or "")
                    ctx.emit("input_library", lib)
        except Exception as exc:  # noqa: BLE001
            logger.warning("document input libraries for %s not prepared: %s", name, exc)
        agents = [{"step": cid, "agent_id": r.get("agent_id"), "agent_name": r.get("agent_name"),
                   "reused": r.get("reused")} for cid, r in (spec.provisioned_agents or {}).items()]
        ctx.emit("workflow_ready", {"workflow_name": name, "description": definition.description,
                                    "step_count": len(definition.steps), "entry_step": definition.entry_step,
                                    "agents": agents, "guardrails": spec.guardrails, "rationale": spec.rationale,
                                    "dag": definition.model_dump(mode="json")})
        ctx.set_layer_summary(self.name, f"Saved '{name}'.")
        return await next(ctx)


# --------------------------------------------------------------------------- compilation
def compile_to_disk(definition: Any, name: str) -> Dict[str, Any]:
    """Writes the Temporal module for ``definition``. Never raises."""
    try:
        from app.services.temporal_workflows_compiler import compile_workflow_to_python

        code = compile_workflow_to_python(definition)
        directory = os.path.abspath(os.path.join(os.getcwd(), _settings().GENERATED_WORKFLOWS_DIR))
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"workflow_{name}.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(code)
        return {"workflow_name": name, "file_path": path}
    except Exception as exc:  # noqa: BLE001
        logger.warning("compiling %s failed: %s", name, exc)
        return {"workflow_name": name, "error": f"{type(exc).__name__}: {exc}"[:800]}


class WorkflowCompilationLayer(WorkflowStepLayer):
    name = "workflow_compilation"
    label = "Compile the workflow"
    detail = "Generate the Temporal module the worker runs."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and _definition(ctx) is not None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        definition = _definition(ctx)
        if ctx.metadata.get(VALIDATION_FAILED_KEY):
            ctx.emit("compiled", {"skipped": True, "error": "Not compiled — the workflow has validation errors."})
            return await next(ctx)
        result = await asyncio.to_thread(compile_to_disk, definition, definition.name)
        ctx.metadata["compiled"] = result
        ctx.emit("compiled", result)
        return await next(ctx)


# --------------------------------------------------------------------------- review
class WorkflowReviewLayer(WorkflowStepLayer):
    name = "workflow_review"
    label = "Review with you"
    detail = "Test, accept, keep as a draft, or roll back."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and _definition(ctx) is not None and plan_control.can_ask(ctx)

    async def _sync(self, ctx: PipelineContext) -> Any:
        from app.services.workflow_engine import engine
        from app.services.workflow_engine.rule_validation import validate_with_rules

        definition = _definition(ctx)
        try:
            stored = await asyncio.to_thread(engine.get_workflow, definition.name)
        except Exception:  # noqa: BLE001
            stored = None
        if stored is None:
            return definition
        h = stored.semantic_hash()
        if ctx.metadata.get(_REVIEWED_HASH_KEY) not in (None, h) or h != definition.semantic_hash():
            result = await validate_with_rules(stored, ctx.client)
            issues = [_issue_dict(i) for i in result.issues]
            ids = {s.id for s in stored.steps}
            issues += [i for i in ctx.metadata.get("build_issues") or []
                       if isinstance(i, dict) and i.get("step_id") in ids]
            errors = [i for i in issues if i.get("severity") == "error"]
            ctx.metadata["validation_error_count"] = len(errors)
            if errors:
                ctx.metadata[VALIDATION_FAILED_KEY] = True
            else:
                ctx.metadata.pop(VALIDATION_FAILED_KEY, None)
            ctx.emit("validation", {"valid": not errors, "error_count": len(errors),
                                    "warning_count": len(issues) - len(errors), "issues": issues})
            ctx.emit("workflow_revised", {"workflow_name": stored.name, "step_count": len(stored.steps)})
            if not errors:
                ctx.emit("compiled", await asyncio.to_thread(compile_to_disk, stored, stored.name))
        ctx.metadata[_REVIEWED_HASH_KEY] = h
        ctx.metadata[_DEFINITION_KEY] = stored
        return stored

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.services.workflow_engine import plan_test

        limit = int(getattr(_settings(), "WORKFLOW_REVIEW_AUTO_TESTS", 1) or 0)
        tested = passed = False
        while True:
            definition = await self._sync(ctx)
            verified, why = verification_state(ctx)
            if verified:
                default, options = "accept", ["test", "accept", "rollback"]
            else:
                auto = int(ctx.metadata.get(_AUTO_TESTS_KEY) or 0)
                default = "test" if auto < limit and retest_worthwhile(ctx) else "draft"
                options = ["test", "draft", "accept", "rollback"]
            answer = await plan_control.ask_user(ctx, "workflow_review", {
                "title": f"Review '{definition.name}'", "workflow_name": definition.name, "verified": verified,
                "not_verified_reason": why or None, "step_count": len(definition.steps)}, options, default)
            choice = answer.get("choice")
            if choice == "test":
                if answer.get("by") == "default":
                    ctx.metadata[_AUTO_TESTS_KEY] = int(ctx.metadata.get(_AUTO_TESTS_KEY) or 0) + 1
                result = await plan_test.test_workflow(definition, ctx.client)
                tested = True
                passed = bool(result.get("passed")) if "passed" in result else not result.get("failed")
                if getattr(_settings(), "WORKFLOW_DRY_RUN", True):
                    try:
                        from app.layers.workflow.verify_layers import run_verification

                        await run_verification(ctx)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("re-verification failed: %s", exc)
                ctx.emit("workflow_test", result)
                continue
            if choice == "draft":
                ctx.metadata[DRAFT_KEY] = True
                ctx.emit("workflow_draft", {"workflow_name": definition.name, "reason": why or None})
                break
            if choice == "rollback":
                await plan_control.roll_back_plan(ctx, "rolled back at review")
                return ctx
            if choice == "accept":
                ctx.metadata[ACCEPTED_KEY] = True
                ctx.emit("workflow_accepted", {"tested": tested, "passed": passed, "verified": verified})
                break
            break
        return await next(ctx)


# --------------------------------------------------------------------------- registration
def _module_sha256(name: str) -> Optional[str]:
    path = os.path.join(os.path.abspath(os.path.join(os.getcwd(), _settings().GENERATED_WORKFLOWS_DIR)),
                        f"workflow_{name}.py")
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


async def register_definition(definition: Any) -> Dict[str, Any]:
    """Registry upsert, then the registration wait. Returns the registration result."""
    from app.auth import workers
    from app.auth.context import current_workspace_id
    from app.providers.temporal import registry

    ws = current_workspace_id()
    queue = workers.current_deployment_name()
    started = time.time()
    row = await asyncio.to_thread(registry.register, ws, definition.name, None, definition.description or None,
                                  queue, _module_sha256(definition.name))
    picked_up = await registry.wait_for_poller(queue, since=started)
    return {"workflow_name": definition.name, "registry_workflow_id": row.get("workflow_id"),
            "worker_deployment": queue, "version": row.get("version"),
            "status": "registered" if picked_up else "pending_worker"}


class WorkflowRegistrationLayer(WorkflowStepLayer):
    name = "workflow_registration"
    label = "Publish the workflow"
    detail = "Register the workflow so the worker runs it."

    def should_run(self, ctx: Any) -> bool:
        return super().should_run(ctx) and _definition(ctx) is not None

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.services.workflow_engine import engine

        definition = _definition(ctx)
        name = definition.name
        verified, why = verification_state(ctx)
        if ctx.metadata.get(VALIDATION_FAILED_KEY):
            ctx.emit("registered", {"skipped": True, "error": "Not registered — the workflow has validation errors. "
                                                              "It is saved and can be fixed in the builder."})
            ctx.emit("done", {"workflow_name": name, "registry_workflow_id": None, "verified": False,
                              "not_verified_reason": why})
            return await next(ctx)
        if ctx.metadata.get(DRAFT_KEY) or (not ctx.metadata.get(ACCEPTED_KEY) and not verified):
            ctx.metadata[DRAFT_KEY] = True
            ctx.emit("status", {"message": f"Not registered — the workflow has not passed verification ({why}). It is "
                                           f"saved as a draft: fix it with Refine with AI or in the builder, then "
                                           f"publish it."})
            ctx.emit("done", {"workflow_name": name, "registry_workflow_id": None, "verified": False,
                              "not_verified_reason": why})
            return await next(ctx)
        registry_id = None
        try:
            if not (ctx.metadata.get("compiled") or {}).get("file_path"):
                ctx.metadata["compiled"] = await asyncio.to_thread(compile_to_disk, definition, name)
            reg = await register_definition(definition)
            registry_id = reg["registry_workflow_id"]
            definition.is_deployed = True
            definition.id = registry_id
            definition.published_hash = definition.semantic_hash()
            await asyncio.to_thread(engine.save_workflow, definition)
            ctx.workflow_spec.registry_workflow_id = registry_id
            ctx.emit("registered", {"workflow_name": name, "registry_workflow_id": registry_id,
                                    "worker_deployment": reg["worker_deployment"],
                                    "registration_pending": reg["status"] == "pending_worker"})
            if reg["status"] == "pending_worker":
                ctx.emit("status", {"message": "Registered — the worker has not picked it up yet; it will within a "
                                               "minute. Until then it runs on the local DAG engine."})
        except Exception as exc:  # noqa: BLE001
            logger.warning("registration of %s failed: %s", name, exc)
            ctx.emit("status", {"message": "Server registration failed. Workflow saved locally — it will run via the "
                                           "local DAG engine."})
        ctx.emit("done", {"workflow_name": name, "registry_workflow_id": registry_id, "verified": verified,
                          **({"not_verified_reason": why} if not verified else {})})
        return await next(ctx)
