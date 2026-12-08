"""``ActivityGapLayer``: resolves every capability routed to "activity" through the
code-requirement pipeline — reuse or build, against the data contract and its neighbours,
with a retry and the user's choice on failure — and records the bindings, version pins
and stored requirements later layers need.

It runs before ``AgentDesignLayer``, so a capability handed to an agent is designed like
any other agent. With a data contract fixing every schema, all activities build at once
(four sequential stages once took most of a 70-minute build); without one, dependency
order lets later activities see the real output schema of earlier ones. Safety refusals
are never worked around.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.core.context import PipelineContext
from app.core.layer import NextFn
from app.core.specs import CodeNeed, CodeResolution
from app.core.stages import emit_sublayer
from app.layers.workflow import plan_control
from app.layers.workflow.base import WorkflowStepLayer

logger = logging.getLogger(__name__)

_FINAL_FAILURES = ("blocked",)
AGENT_HANDOVER_NOTE = ("This step was planned as code; carry it out exactly as specified: compute every figure "
                       "precisely (use the code interpreter for arithmetic, never estimate) and apply every rule as "
                       "written, returning exactly the fields of the output record.")
_RELAY_STAGES = ("reuse", "author", "submit", "contract", "preflight", "credentials", "smoke", "rollback")


def _short(text: Any, n: int = 300) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _resolved(res: Optional[CodeResolution]) -> bool:
    return res is not None and res.status in ("reused", "built", "pending_approval")


def activity_waves(capabilities: List[Any], activity_ids: List[str]) -> Dict[str, int]:
    """For each activity: how many activity ancestors it has (through any capability)."""
    deps = {c.id: list(c.depends_on or []) for c in capabilities}
    acts = set(activity_ids)
    memo: Dict[str, int] = {}

    def depth(cid: str, stack: frozenset) -> int:
        if cid in memo:
            return memo[cid]
        best = 0
        for d in deps.get(cid, []):
            if d in stack:
                continue  # cut cycles
            best = max(best, depth(d, stack | {d}) + (1 if d in acts else 0))
        memo[cid] = best
        return best

    return {a: depth(a, frozenset({a})) for a in activity_ids}


def share_upstream_schemas(need: CodeNeed, built: Dict[str, Dict[str, Any]]) -> None:
    for u in need.upstream or []:
        schema = (built.get(u.get("id")) or {}).get("output_schema")
        if schema and not u.get("output_schema"):
            u["output_schema"] = schema


def hand_to_agent(ctx: PipelineContext, cap: Any, resolution: Optional[CodeResolution] = None) -> None:
    cap.kind = "agent"
    why = _short(getattr(resolution, "message", "") or "no code could be built")
    cap.mode_rationale = ((cap.mode_rationale or "") + f" Planned as code, but it could not be built ({why}); an agent "
                          f"does it instead.").strip()
    if AGENT_HANDOVER_NOTE not in (cap.purpose or ""):
        cap.purpose = f"{cap.purpose or ''} {AGENT_HANDOVER_NOTE}".strip()
    ctx.emit("status", {"message": f"'{cap.name}' could not be built as code — an agent will do it"})


def _catalogue(res: CodeResolution, cap: Any) -> Dict[str, Any]:
    req = res.requirement
    params = (req.input_schema if req else None) or {}
    return {"name": res.name, "description": (req.description if req else "") or cap.purpose,
            "parameters": params, "required": list(params.get("required") or []),
            "output_schema": res.output_schema, "version": res.version}


class ActivityGapLayer(WorkflowStepLayer):
    name = "activity_gap"
    label = "Resolve activities"
    detail = "Reuse or build the code for every step that runs as an activity."

    def _need_for(self, ctx: PipelineContext, cap: Any, by_id: Dict[str, Any]) -> CodeNeed:
        from app.build_prereqs import guidance as prerequisites
        from app.knowledge import industry_pipeline
        from app.layers.workflow import data_contract_layer as dc

        spec = ctx.workflow_spec
        ins, outs = dc.input_schema_for(spec, cap.id), dc.output_schema_for(spec, cap.id)
        contract = {"input_schema": ins, "output_schema": outs} if (ins or outs) else None
        upstream = [{"id": d, "name": by_id[d].name, "kind": by_id[d].kind, "outputs": by_id[d].outputs}
                    for d in cap.depends_on or [] if d in by_id]
        downstream = [{"id": c.id, "name": c.name, "kind": c.kind, "inputs": c.inputs}
                      for c in spec.capabilities or [] if cap.id in (c.depends_on or [])]
        lines = prerequisites.code_guidance(ctx, cap.id)
        try:
            industry = industry_pipeline.code_items(ctx, f"{cap.name} {cap.purpose}")
        except Exception:  # noqa: BLE001
            industry = []
        return CodeNeed(purpose="activity", origin="workflow", intent=cap.purpose, name_hint=cap.name, goal=spec.goal,
                        capability={"id": cap.id, "name": cap.name, "purpose": cap.purpose, "inputs": cap.inputs,
                                    "outputs": cap.outputs},
                        contract=contract, upstream=upstream, downstream=downstream,
                        guidance="\n".join(lines) or None, industry_knowledge=industry)

    def _relay(self, ctx: PipelineContext):
        def on_event(event: Dict[str, Any]) -> None:
            if not isinstance(event, dict):
                return
            cap_id = event.get("capability_id")
            stage = event.get("stage")
            message = str(event.get("message") or "")
            if cap_id and message:
                emit_sublayer(ctx, self.name, f"build:{cap_id}", "active", detail=_short(message, 200))
            if stage in _RELAY_STAGES and message:
                ctx.emit("status", {"message": _short(f"{event.get('need_name') or ''}: {message}", 300)})
        return on_event

    async def _resolve(self, ctx: PipelineContext, needs: List[CodeNeed], concurrency: int) -> List[CodeResolution]:
        from app.build_prereqs.code_check import CodeCheck
        from app.layers.codegen import resolve_code_needs

        check = ctx.metadata.get("code_check") or CodeCheck(ctx)
        ctx.metadata["code_check"] = check
        return await resolve_code_needs(needs, client=ctx.client, on_event=self._relay(ctx), concurrency=concurrency,
                                        code_check=check)

    async def _retry(self, ctx: PipelineContext, needs: Dict[str, CodeNeed], results: Dict[str, CodeResolution],
                     ids: List[str], concurrency: int = 1) -> None:
        todo = [needs[i] for i in ids]
        fresh = await self._resolve(ctx, todo, concurrency)
        for cid, res in zip(ids, fresh):
            old = results.get(cid)
            if _resolved(res) or old is None:
                results[cid] = res
            elif old.retry_requirement is not None and res.retry_requirement is None:
                res.retry_requirement = old.retry_requirement  # never lose a checked spec
                results[cid] = res
            else:
                results[cid] = res

    def _record_new(self, ctx: PipelineContext, results: Dict[str, CodeResolution], recorded: set) -> None:
        for cid, res in results.items():
            if res.created and res.tool_id and res.tool_id not in recorded:
                recorded.add(res.tool_id)
                plan_control.record_created(ctx, "activity", res.tool_id, res.name or cid, version=res.version,
                                            capability_id=cid)

    async def process(self, ctx: PipelineContext, next: NextFn) -> PipelineContext:  # noqa: A002
        from app.config import settings

        spec = ctx.workflow_spec
        bound = ctx.metadata.get("database_query_bindings") or {}
        targets = [c for c in spec.capabilities or [] if c.kind == "activity" and c.id not in bound]
        if not targets:
            ctx.emit("activity_plan", {"reused": [], "built": [], "failed": [],
                                       "note": "Every step needs judgement — no activities to build."})
            return await next(ctx)
        by_id = {c.id: c for c in spec.capabilities or []}
        needs = {c.id: self._need_for(ctx, c, by_id) for c in targets}
        for c in targets:
            emit_sublayer(ctx, self.name, f"build:{c.id}", "pending", label=f"Build {c.name}")
        concurrency = int(getattr(settings, "TOOL_SYNTHESIS_CONCURRENCY", 6) or 6)
        all_contracted = all((n.contract or {}).get("output_schema") for n in needs.values())
        waves = {cid: 0 for cid in needs} if all_contracted else activity_waves(spec.capabilities or [], list(needs))
        order = sorted(set(waves.values()))
        results: Dict[str, CodeResolution] = {}
        built_schemas: Dict[str, Dict[str, Any]] = {}
        for n_wave, wave in enumerate(order, 1):
            ids = [cid for cid, w in waves.items() if w == wave]
            if len(order) > 1:
                ctx.emit("status", {"message": f"Building activities — stage {n_wave} of {len(order)} "
                                               f"({len(ids)} activities)…"})
            for cid in ids:
                share_upstream_schemas(needs[cid], built_schemas)
            for cid, res in zip(ids, await self._resolve(ctx, [needs[c] for c in ids], concurrency)):
                results[cid] = res
                if _resolved(res):
                    built_schemas[cid] = {"output_schema": res.output_schema}
        recorded: set = set()
        self._record_new(ctx, results, recorded)

        failing = [cid for cid, r in results.items() if not _resolved(r) and r.status not in _FINAL_FAILURES]
        if failing:
            ctx.emit("status", {"message": f"Retrying {len(failing)} activit(ies) that could not be built…"})
            await self._retry(ctx, needs, results, failing)
            self._record_new(ctx, results, recorded)
        attempts = 2 if failing else 1
        handed: List[str] = []
        while True:
            open_ = [cid for cid, r in results.items() if not _resolved(r) and cid not in handed]
            if not open_ or not plan_control.can_ask(ctx):
                break
            rows = [{"id": cid, "name": by_id[cid].name, "step": cid, "error": results[cid].message,
                     "status": results[cid].status, "retry_requirement": results[cid].retry_requirement is not None}
                    for cid in open_]
            rec = plan_control.recommended_for_activities(rows, attempts, _FINAL_FAILURES)
            answer = await plan_control.ask_build_failed(ctx, "activity", rows, attempts, recommend=rec,
                                                         options=plan_control.ACTIVITY_FAILED_OPTIONS)
            choice = answer.get("choice")
            if choice == "retry":
                msg = answer.get("message") or ""
                if msg:
                    for cid in open_:
                        needs[cid].guidance = ((needs[cid].guidance or "") + "\n" + msg).strip()
                await self._retry(ctx, needs, results, [c for c in open_ if results[c].status not in _FINAL_FAILURES]
                                  or open_)
                self._record_new(ctx, results, recorded)
                attempts += 1
                continue
            if choice == "rollback":
                await plan_control.roll_back_plan(ctx, "activities could not be built")
                return await next(ctx)
            if choice == "agent":
                before = len(handed)
                for cid in open_:
                    r = results[cid]
                    if r.status not in _FINAL_FAILURES and r.retry_requirement is None:
                        hand_to_agent(ctx, by_id[cid], r)
                        handed.append(cid)
                if len(handed) > before:
                    continue
            break

        self._record(ctx, targets, results, handed)
        return await next(ctx)

    def _record(self, ctx: PipelineContext, targets: List[Any], results: Dict[str, CodeResolution],
                handed: List[str]) -> None:
        from app.knowledge import industry_pipeline

        md = ctx.metadata
        bindings = md.setdefault("activity_bindings", {})
        versions = md.setdefault("activity_versions", {})
        requirements = md.setdefault("activity_requirements", {})
        issues = md.setdefault("build_issues", [])
        inv = ctx.workflow_spec.inventory if isinstance(ctx.workflow_spec.inventory, dict) else {}
        ctx.workflow_spec.inventory = inv
        catalogue = inv.setdefault("activities", [])
        reused, built, failed = [], [], []
        for cap in targets:
            res = results.get(cap.id)
            if cap.id in handed:
                emit_sublayer(ctx, self.name, f"build:{cap.id}", "skipped",
                              detail="No code could be built — an agent does this step instead.")
                continue
            if _resolved(res):
                bindings[cap.id] = res.name
                versions[cap.id] = res.version
                if res.requirement is not None:
                    requirements[cap.id] = res.requirement.as_request()
                    refs = getattr(res.requirement, "industry_refs", None) or []
                    if refs:
                        try:
                            industry_pipeline.record_items(ctx, self.name, refs, target=cap.id)
                        except Exception:  # noqa: BLE001
                            pass
                if not any(a.get("name") == res.name for a in catalogue):
                    catalogue.append(_catalogue(res, cap))
                (reused if res.status == "reused" else built).append({"capability_id": cap.id, "name": res.name,
                                                                      "version": res.version, "status": res.status})
                emit_sublayer(ctx, self.name, f"build:{cap.id}", "completed", detail=f"{res.status}: {res.name}")
            elif res is not None and res.retry_requirement is not None:
                req = res.retry_requirement
                bindings[cap.id] = req.name
                requirements[cap.id] = req.as_request()
                issues.append({"severity": "warning", "code": "activity.deferred", "step_id": cap.id,
                               "message": f"Activity '{req.name}' for '{cap.name}' could not be built now "
                                          f"({_short(res.message)}); it will be built from its checked specification "
                                          f"on the first run."})
                failed.append({"capability_id": cap.id, "name": req.name, "deferred": True, "error": res.message})
                emit_sublayer(ctx, self.name, f"build:{cap.id}", "failed", detail="deferred to the first run")
            else:
                msg = _short(getattr(res, "message", "") or "no outcome")
                issues.append({"severity": "error", "code": "activity.unbuilt", "step_id": cap.id,
                               "message": f"No activity could be built for '{cap.name}': {msg}. Retry the build or "
                                          f"write its code, then register the workflow."})
                failed.append({"capability_id": cap.id, "error": msg, "status": getattr(res, "status", None)})
                emit_sublayer(ctx, self.name, f"build:{cap.id}", "failed", detail=msg)
        ctx.emit("activity_plan", {"reused": reused, "built": built, "failed": failed})
        ctx.set_layer_summary(self.name, f"{len(reused)} reused, {len(built)} built, {len(failed)} failed"
                              + (f", {len(handed)} handed to an agent" if handed else "") + ".")
