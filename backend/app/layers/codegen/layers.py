"""The code-requirement layers R1–R8 and their shared ``RequirementContext``.

Each layer answers one question about building a tool or activity. A layer that settles
the outcome calls ``ctx.finish(...)`` and the pipeline stops there. The deterministic
contract fit is checked before asking the model about the catalogue: asking about the
whole catalogue cost 60–95k-character prompts per activity, only to refuse its choice.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from app.core.specs import CodeNeed, CodeRequirement, CodeResolution
from app.layers.codegen import preflight
from app.layers.codegen.profiles import RequirementProfile, snake

logger = logging.getLogger(__name__)

_STAGE_AT = {"normalise": .03, "policy_gate": .06, "reuse": .10, "author": .15, "contract": .25, "preflight": .28,
             "credentials": .30, "submit": .33, "smoke": .90, "rollback": .95, "corrected": .97}
_BUILD_BAND = (0.35, 0.88)
_BUILD_AT = {"intake": .05, "test_plan": .15, "review": .90, "done": 1.0}
_ATTEMPTS_BAND = (0.20, 0.85)
_ATTEMPT_RE = re.compile(r"attempt\s+(\d+)\s*/\s*(\d+)", re.I)
MAX_REAUTHORS = 2


@dataclass
class RequirementContext:
    need: CodeNeed
    profile: RequirementProfile
    client: Any = None
    on_event: Optional[Callable[[Dict[str, Any]], Any]] = None
    catalogue: List[Dict[str, Any]] = field(default_factory=list)
    normalised: Optional[Dict[str, Any]] = None
    requirement: Optional[CodeRequirement] = None
    issues: List[str] = field(default_factory=list)
    reauthors: int = 0
    build: Optional[Dict[str, Any]] = None
    resolution: Optional[CodeResolution] = None
    valid_requirement: Optional[CodeRequirement] = None
    smoke_problems: List[str] = field(default_factory=list)
    must_succeed: List[Dict[str, Any]] = field(default_factory=list)
    code_check: Any = None
    attempt_budget: Optional[int] = None
    example_reauthored: bool = False

    # ------------------------------------------------------------------ progress
    def _fraction(self, stage: str, data: Dict[str, Any]) -> Optional[float]:
        if stage in _STAGE_AT:
            return _STAGE_AT[stage]
        if stage != "build":
            return None
        lo, hi = _BUILD_BAND
        inner = None
        bstage = data.get("build_stage")
        if bstage in _BUILD_AT:
            inner = _BUILD_AT[bstage]
        attempt = total = None
        verify = data.get("data") if isinstance(data.get("data"), dict) else {}
        if verify.get("attempt") and verify.get("total"):
            attempt, total = verify["attempt"], verify["total"]
        else:
            m = _ATTEMPT_RE.search(str(data.get("message") or ""))
            if m:
                attempt, total = int(m.group(1)), int(m.group(2))
        if attempt and total:
            a_lo, a_hi = _ATTEMPTS_BAND
            inner = a_lo + (a_hi - a_lo) * min(1.0, (attempt - 1) / max(1, total))
        return None if inner is None else lo + (hi - lo) * inner

    def emit(self, stage: str, message: str, **data: Any) -> None:
        logger.info("[codegen %s] %s: %s", self.need.name_hint or self.need.purpose, stage, message)
        event = {"stage": stage, "message": message, **data}
        try:
            from app import progress

            fraction = self._fraction(stage, event)
            progress.report(message[:200], done=fraction, total=1.0 if fraction is not None else None)
        except Exception:  # noqa: BLE001
            pass
        if self.on_event is not None:
            try:
                res = self.on_event(event)
                if hasattr(res, "__await__"):
                    import asyncio

                    asyncio.ensure_future(res)
            except Exception as exc:  # noqa: BLE001
                logger.debug("code event relay failed: %s", exc)

    def finish(self, status: str, message: str = "", **fields: Any) -> CodeResolution:
        req = self.requirement
        res = CodeResolution(status=status, purpose=self.need.purpose, message=message,
                             name=fields.pop("name", None) or (req.name if req else None),
                             output_schema=fields.pop("output_schema", None) or (req.output_schema if req else None),
                             requirement=fields.pop("requirement", None) or req)
        for k, v in fields.items():
            if hasattr(res, k):
                setattr(res, k, v)
        self.resolution = res
        return res


async def _decide_json(ctx: RequirementContext, route: str, system: str, user: str) -> Any:
    from app import llm_routes
    from app.core.decision import decide, parse_json

    raw = await decide(ctx.client, llm_routes.route_for(route), system, user, phase=route)
    return parse_json(raw)


class CodeLayer:
    name = "code"

    async def run(self, ctx: RequirementContext) -> None:
        raise NotImplementedError


# --------------------------------------------------------------------------- R1
class NeedNormalisationLayer(CodeLayer):
    name = "normalise"

    async def run(self, ctx: RequirementContext) -> None:
        need = ctx.need
        if need.capability or need.draft:
            src = need.capability or need.draft or {}
            ctx.normalised = {"name": snake(need.name_hint or src.get("name") or need.intent),
                              "summary": src.get("purpose") or src.get("description") or need.intent,
                              "inputs": src.get("inputs") or [], "outputs": src.get("outputs") or []}
            return
        if not str(need.intent or "").strip():
            ctx.finish("failed", "Nothing to build: the request is empty.")
            return
        from app.prompts_codegen import NEED_NORMALISE_SYSTEM

        ctx.emit("normalise", "working out exactly what is needed")
        try:
            data = await _decide_json(ctx, "need_normalise", NEED_NORMALISE_SYSTEM,
                                      f"Purpose: {ctx.profile.noun}\nRequest: {need.intent}")
        except Exception as exc:  # noqa: BLE001
            logger.info("need normalisation failed: %s", exc)
            data = None
        if not isinstance(data, dict):
            data = {"summary": need.intent}
        ctx.normalised = data
        if data.get("name") and not need.name_hint:
            need.name_hint = snake(data["name"])


# --------------------------------------------------------------------------- R2
class PolicyGateLayer(CodeLayer):
    name = "policy_gate"

    async def run(self, ctx: RequirementContext) -> None:
        need = ctx.need
        if need.purpose == "tool":
            try:
                from app.rules import store as rules_store

                for r in rules_store.list_rules():
                    if r.get("enabled") and r.get("always_on") and r.get("type") == "reviewed_tools_only":
                        ctx.finish("blocked", f"Rule '{r.get('name')}' allows reviewed tools only.",
                                   reason=f"rule:{r.get('id')}")
                        return
            except Exception as exc:  # noqa: BLE001
                logger.debug("rule check skipped: %s", exc)
        if need.origin == "runtime":
            return
        from app.safety import apply as safety
        from app.safety import store as safety_store

        point = safety.screen_point(need.purpose, need.origin)
        rules = safety_store.rules_for(point)
        if not rules:
            ctx.emit("policy_gate", "No tool safety rules apply here — not screened.")
            return
        ctx.emit("policy_gate", "checking the request against the tool safety rules")
        request = json.dumps({"intent": need.intent, "guidance": need.guidance, "normalised": ctx.normalised,
                              "requirement": need.requirement.as_request() if isinstance(need.requirement,
                                                                                        CodeRequirement) else
                              need.requirement}, ensure_ascii=False, default=str)[:12000]
        try:
            verdict = await _decide_json(ctx, "policy_gate", safety.screen_prompt(rules), f"REQUEST:\n{request}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("policy gate unavailable: %s", exc)
            verdict = None
        judged = safety.judge(rules, verdict)
        for w in judged.get("warnings") or []:
            ctx.emit("policy_gate", f"safety warning: {w}")
        if judged.get("blocked"):
            ctx.finish("blocked", judged.get("reason") or "Blocked by a tool safety rule.",
                       reason="policy" if isinstance(verdict, dict) else "policy_unavailable")


# --------------------------------------------------------------------------- R3
def _catalogue_entry(tool: Dict[str, Any]) -> Dict[str, Any]:
    params = tool.get("parameters") or tool.get("input_schema") or {}
    return {"name": tool.get("name"), "description": tool.get("description") or "", "parameters": params,
            "required": list(tool.get("required") or (params.get("required") if isinstance(params, dict) else [])
                             or []),
            "output_schema": tool.get("output_schema"), "version": tool.get("version"),
            "tool_id": tool.get("id") or tool.get("tool_id")}


def contract_misfit(contract: Optional[Dict[str, Any]], tool: Dict[str, Any]) -> List[str]:
    if not contract:
        return []
    problems: List[str] = []
    entry = _catalogue_entry(tool)
    params = (entry["parameters"] or {}).get("properties") or {}
    outs = (entry["output_schema"] or {}).get("properties") or {}
    for side, schema, have, word in (("input", contract.get("input_schema"), params, "takes"),
                                     ("output", contract.get("output_schema"), outs, "returns")):
        for rec, rschema in ((schema or {}).get("properties") or {}).items():
            if rec not in have:
                problems.append(f"{word} no '{rec}'")
                continue
            needed = (rschema or {}).get("required") or []
            got = ((have[rec] or {}).get("properties") or {}) if isinstance(have[rec], dict) else {}
            lacking = [f for f in needed if got and f not in got]
            if lacking:
                problems.append(f"its '{rec}' lacks {', '.join(lacking)}")
    return problems


class ReuseResolutionLayer(CodeLayer):
    name = "reuse"

    async def run(self, ctx: RequirementContext) -> None:
        need = ctx.need
        if need.origin == "runtime":
            return
        candidates = [t for t in ctx.catalogue if ctx.profile.in_catalogue(t)]
        if need.contract:
            candidates = [t for t in candidates if not contract_misfit(need.contract, t)]
        if not candidates:
            return
        from app.prompts_codegen import REUSE_EXTRA_ACTIVITY, REUSE_EXTRA_TOOL, REUSE_SYSTEM

        ctx.emit("reuse", f"checking {len(candidates)} existing {ctx.profile.noun}(s) for one that already fits")
        extra = REUSE_EXTRA_ACTIVITY if need.purpose == "activity" else REUSE_EXTRA_TOOL
        system = REUSE_SYSTEM.replace("{noun}", ctx.profile.noun).replace("{extra}", extra)
        user = ("NEEDED:\n" + json.dumps({"intent": need.intent, "normalised": ctx.normalised,
                                          "contract": need.contract}, ensure_ascii=False, default=str)[:6000]
                + "\n\nCANDIDATES:\n" + json.dumps([_catalogue_entry(t) for t in candidates], ensure_ascii=False,
                                                   default=str)[:24000])
        try:
            data = await _decide_json(ctx, "reuse_resolution", system, user)
        except Exception as exc:  # noqa: BLE001
            logger.info("reuse check failed; building a new one: %s", exc)
            return
        if not isinstance(data, dict) or data.get("action") != "exists":
            return
        found = next((t for t in candidates if t.get("name") == data.get("existing_name")), None)
        if found is None or contract_misfit(need.contract, found):
            return
        entry = _catalogue_entry(found)
        ctx.emit("reuse", f"reusing the existing {ctx.profile.noun} '{entry['name']}': {data.get('reason') or ''}")
        ctx.finish("reused", str(data.get("reason") or f"Reused existing {ctx.profile.noun} '{entry['name']}'"),
                   name=entry["name"], version=entry["version"], tool_id=entry["tool_id"],
                   output_schema=entry["output_schema"])


# --------------------------------------------------------------------------- R4
def clean_checks(raw: Any) -> List[Dict[str, Any]]:
    out = []
    for i, c in enumerate(raw if isinstance(raw, list) else [], 1):
        if not isinstance(c, dict) or not c.get("requirement"):
            continue
        out.append({"code": str(c.get("code") or f"check_{i}")[:80], "requirement": str(c["requirement"])[:300]})
    return out[:12]


def _industry_refs(answer: Dict[str, Any], need: CodeNeed) -> List[str]:
    given = {str(i.get("ref")) for i in need.industry_knowledge or [] if isinstance(i, dict)}
    refs = answer.get("industry_refs") or []
    return [r for r in (refs if isinstance(refs, list) else []) if isinstance(r, str)
            and r.startswith("industry:") and r in given]


def requirement_from_answer(data: Dict[str, Any], need: CodeNeed,
                            normalised: Optional[Dict[str, Any]] = None) -> CodeRequirement:
    ins = data.get("input_schema")
    if not isinstance(ins, dict) and isinstance(data.get("parameters"), dict):
        params = data["parameters"]
        ins = params if params.get("type") == "object" else {"type": "object", "properties": params,
                                                              "required": list(data.get("required") or [])}
    name = data.get("name") or need.name_hint or (normalised or {}).get("name") or need.intent
    req = CodeRequirement(
        name=snake(name), description=str(data.get("description") or (normalised or {}).get("summary") or ""),
        purpose=need.purpose, kind=data.get("kind") or "pure",
        input_schema=ins or {"type": "object", "properties": {}, "required": []},
        output_schema=data.get("output_schema") if isinstance(data.get("output_schema"), dict) else None,
        examples=[e for e in data.get("examples") or [] if isinstance(e, dict)],
        api_details=data.get("api_details") or preflight.PURE,
        secrets=[str(s) for s in data.get("secrets") or [] if s],
        side_effects=data.get("side_effects") or "none",
        http_fixtures=[f for f in data.get("http_fixtures") or [] if isinstance(f, dict)],
        origin=need.origin, checks=clean_checks(data.get("checks")),
        industry_knowledge=list(need.industry_knowledge or []))
    req.industry_refs = _industry_refs(data, need)
    return req


class SpecAuthoringLayer(CodeLayer):
    name = "author"

    async def run(self, ctx: RequirementContext) -> None:
        from app.safety import apply as safety

        n = ctx.reauthors + 1
        ctx.emit("author", "writing the specification" if not ctx.issues else
                 f"rewriting the specification (round {n}) to fix: {'; '.join(ctx.issues)[:300]}")
        system = safety.apply(ctx.profile.author_system, "spec_authoring")
        user = ctx.profile.author_user(ctx.need, ctx.normalised, ctx.issues, ctx.requirement)
        try:
            data = await _decide_json(ctx, "spec_author", system, user)
        except Exception as exc:  # noqa: BLE001
            ctx.finish("failed", f"Could not author the specification: {exc}")
            return
        if not isinstance(data, dict):
            ctx.finish("failed", "The specification author returned no usable JSON.")
            return
        ctx.requirement = requirement_from_answer(data, ctx.need, ctx.normalised)
        ctx.issues = []


# --------------------------------------------------------------------------- R5 and R6
class ContractBindingLayer(CodeLayer):
    name = "contract"

    async def run(self, ctx: RequirementContext) -> None:
        issues = ctx.profile.bind_contract(ctx.need, ctx.requirement)
        if issues:
            ctx.emit("contract", f"{len(issues)} contract problem(s): {'; '.join(issues)[:300]}")
        ctx.issues += issues


class SpecPreflightLayer(CodeLayer):
    name = "preflight"

    async def run(self, ctx: RequirementContext) -> None:
        taken = [t.get("name") for t in ctx.catalogue if t.get("name")]
        keep = ctx.need.origin in ("runtime", "feedback")
        preflight.normalise(ctx.requirement, taken, keep_name=keep)
        issues = preflight.check(ctx.requirement) + ctx.profile.preflight(ctx.need, ctx.requirement)
        if issues:
            ctx.emit("preflight", f"{len(issues)} specification problem(s): {'; '.join(issues)[:300]}")
        ctx.issues += issues


# --------------------------------------------------------------------------- R4b
class CredentialCheckLayer(CodeLayer):
    name = "credentials"

    async def run(self, ctx: RequirementContext) -> None:
        from app.config import settings

        req = ctx.requirement
        if (not getattr(settings, "PREREQ_CODE_CHECK", True) or not req or not req.secrets
                or ctx.need.origin in ("runtime", "feedback")):
            return
        check = ctx.code_check
        if check is None:
            return
        todo = [s for s in req.secrets if not check.settled(s)]
        if not todo:
            return
        ctx.emit("credentials", f"checking the credential(s) it reads: {', '.join(todo)}")
        choice, items = await check.settle(todo, req.name, why=req.description[:300])
        if choice != "continue":
            if choice == "cancel":
                msg = "Not built: you stopped it at the credential check."
            else:
                missing = ", ".join(i.name for i in items if not i.settled)
                msg = (f"Not built: it needs {missing or ', '.join(todo)} and nobody could be asked. Add them in "
                       f"Settings → Vault and build it again.")
            ctx.finish("blocked", msg, reason="prerequisites")
            return
        for spec_name, item in zip(todo, items):
            if item.status == "vault" and item.name and item.name != spec_name:
                req.secrets = [item.name if s == spec_name else s for s in req.secrets]
                req.api_details = (req.api_details or "").replace(spec_name, item.name)
            elif item.status == "skipped":
                note = (f"Do not use {spec_name}: the user chose to proceed without it."
                        + (f" Instead: {item.instruction}" if item.instruction else ""))
                ctx.need.guidance = ((ctx.need.guidance or "") + "\n" + note).strip()
                ctx.issues.append(f"the specification reads {spec_name}, which the user will not provide — "
                                  f"{item.instruction or 'do without it'}")


# --------------------------------------------------------------------------- R7
def example_mismatches(build: Optional[Dict[str, Any]]) -> List[str]:
    if not build:
        return []
    report = build.get("report") or {}
    out = [str(c.get("detail") or "")[:400] for c in report.get("cases") or []
           if isinstance(c, dict) and "worked example" in str(c.get("detail") or "")]
    if not out and "last stage: example_mismatch" in str(build.get("message") or ""):
        out.append(str(build.get("message"))[:400])
    return out


class SubmitAndTrackLayer(CodeLayer):
    name = "submit"

    async def run(self, ctx: RequirementContext) -> None:
        from app.services.tool_resolver import tool_resolver

        ctx.valid_requirement = ctx.requirement
        ctx.emit("submit", f"submitting '{ctx.requirement.name}' to the tool service to build and verify")

        def relay(event: Dict[str, Any]) -> None:
            if not isinstance(event, dict):
                return
            ctx.emit("build", str(event.get("message") or event.get("stage") or ""),
                     build_stage=event.get("stage"), data=event.get("data"))

        build = await tool_resolver.run_synthesis(ctx.requirement.as_request(), on_event=relay)
        ctx.build = build or {}
        status = ctx.build.get("status")
        if status == "spec_invalid":
            ctx.issues += [str(i) for i in ctx.build.get("issues") or []] or [str(ctx.build.get("message"))]
            return
        if status in ("failed", "error"):
            mism = example_mismatches(ctx.build)
            if mism and not ctx.example_reauthored and ctx.reauthors < MAX_REAUTHORS:
                ctx.example_reauthored = True
                ctx.issues.append("The generated code could not reproduce these worked example outputs: "
                                  + "; ".join(mism)[:1500] + ". Recompute each stated value step by step from the "
                                  "rules; leave out any output field whose exact value cannot be computed "
                                  "deterministically")


# --------------------------------------------------------------------------- R7b
class SmokeTestLayer(CodeLayer):
    name = "smoke"

    async def run(self, ctx: RequirementContext) -> None:
        from app.layers.codegen import smoke
        from app.services import tool_registry

        build = ctx.build or {}
        if build.get("status") != "approved" or not build.get("tool_id") or not smoke.smoke_testable(ctx.requirement):
            return
        try:
            await tool_registry.refresh_dynamic_tools()
        except Exception as exc:  # noqa: BLE001
            logger.debug("refresh before smoke test failed: %s", exc)
        target = {**build, "tool_name": build.get("tool_name") or build.get("name") or ctx.requirement.name}
        ctx.emit("smoke", "running the built version against its worked examples")
        problems = await smoke.smoke_test(ctx.requirement, target)
        if ctx.must_succeed:
            problems += await smoke.must_run(target, ctx.must_succeed)
        if not problems:
            return
        message = await smoke.roll_back(target)
        ctx.emit("rollback", f"built broken — rolled back: {'; '.join(problems)[:300]} ({message})")
        ctx.smoke_problems = problems
        ctx.issues.append(f"The built code failed when executed ({'; '.join(problems)[:1200]})")
        ctx.build = {**build, "status": "failed", "rolled_back": True,
                     "message": "Built, but it failed when executed; the version was rolled back."}


# --------------------------------------------------------------------------- R8
class BindAndRefreshLayer(CodeLayer):
    name = "bind"

    async def run(self, ctx: RequirementContext) -> None:
        from app.services import tool_registry

        try:
            await tool_registry.refresh_dynamic_tools()
        except Exception as exc:  # noqa: BLE001
            logger.debug("dynamic tools not refreshed: %s", exc)
        if ctx.resolution is not None:
            return
        build = ctx.build or {}
        corrected = build.get("corrected_examples") or (build.get("report") or {}).get("corrected_examples") or []
        if corrected and ctx.requirement is not None:
            ctx.requirement.examples = [e for e in corrected if isinstance(e, dict)] or ctx.requirement.examples
            ctx.emit("corrected", f"{len(corrected)} worked example(s) corrected by the tool service's reference "
                                  f"check")
        status = build.get("status")
        fields = {"name": build.get("tool_name") or build.get("name") or (ctx.requirement.name if ctx.requirement
                                                                          else None),
                  "version": build.get("version"), "tool_id": build.get("tool_id"),
                  "output_schema": build.get("output_schema") or (ctx.requirement.output_schema if ctx.requirement
                                                                  else None),
                  "review_required": bool(build.get("review_required")), "created": status in ("approved",
                                                                                               "pending_approval"),
                  "issues": [str(i) for i in build.get("issues") or []] + list(ctx.issues or [])}
        if status == "approved":
            ctx.finish("built", build.get("message") or "Built, verified and approved", **fields)
        elif status == "pending_approval":
            ctx.finish("pending_approval", build.get("message") or "Built and verified; awaiting approval", **fields)
        else:
            ctx.finish("failed", build.get("message") or "The build failed.",
                       rolled_back=bool(build.get("rolled_back")), **fields)
