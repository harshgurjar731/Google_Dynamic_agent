"""The code-requirement pipeline entry points.

``resolve_code_need`` takes one need from intent to a usable tool or activity (reused,
built, pending approval, blocked or failed) and never raises. ``resolve_code_needs``
resolves several concurrently.

Google Cloud build: ``_default_client()`` returns ``dependencies.get_ai_client()``.

A runtime recovery rebuilds the stored requirement exactly, without re-authoring it. A
rebuild from feedback is re-screened by the policy gate. ``retry_requirement`` lets a
later run-time attempt rebuild from a spec known to be good.
"""
from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any, Callable, Dict, List, Optional

from app.core.specs import CodeNeed, CodeRequirement, CodeResolution
from app.layers.codegen import feedback as feedback_mod
from app.layers.codegen.layers import (MAX_REAUTHORS, BindAndRefreshLayer, ContractBindingLayer,
                                       CredentialCheckLayer, NeedNormalisationLayer, PolicyGateLayer,
                                       RequirementContext, ReuseResolutionLayer, SmokeTestLayer, SpecAuthoringLayer,
                                       SpecPreflightLayer, SubmitAndTrackLayer)
from app.layers.codegen.profiles import profile_for

logger = logging.getLogger(__name__)

MAX_FEEDBACK_BUILDS = 2

_R1 = NeedNormalisationLayer()
_R2 = PolicyGateLayer()
_R3 = ReuseResolutionLayer()
_R4 = SpecAuthoringLayer()
_R5 = ContractBindingLayer()
_R6 = SpecPreflightLayer()
_R4b = CredentialCheckLayer()
_R7 = SubmitAndTrackLayer()
_R7b = SmokeTestLayer()
_R8 = BindAndRefreshLayer()


def _default_client() -> Any:
    from app.dependencies import get_ai_client

    return get_ai_client()


async def _catalogue() -> List[Dict[str, Any]]:
    from app.services.tool_resolver import tool_resolver

    try:
        return list(await tool_resolver.list_tools() or [])
    except Exception as exc:  # noqa: BLE001
        logger.info("tool catalogue unavailable: %s", exc)
        return []


async def resolve_code_need(need: CodeNeed, client: Any = None, on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
                            catalogue: Optional[List[Dict[str, Any]]] = None,
                            must_succeed: Optional[List[Dict[str, Any]]] = None,
                            code_check: Any = None) -> CodeResolution:
    ctx = RequirementContext(need=need, profile=profile_for(need.purpose), client=client or _default_client(),
                             on_event=on_event, must_succeed=list(must_succeed or []), code_check=code_check)
    try:
        ctx.catalogue = catalogue if catalogue is not None else await _catalogue()
        await _run(ctx)
        return ctx.resolution or ctx.finish("failed", "The code pipeline ended without an outcome.")
    except Exception as exc:  # noqa: BLE001 - never raises
        logger.exception("code need failed")
        return ctx.resolution or CodeResolution(status="failed", purpose=need.purpose,
                                                message=f"{type(exc).__name__}: {exc}",
                                                requirement=ctx.requirement)


async def _step(layer: Any, ctx: RequirementContext) -> bool:
    """Runs a layer; true when the outcome is settled."""
    await layer.run(ctx)
    return ctx.resolution is not None


async def _run(ctx: RequirementContext) -> None:
    need = ctx.need
    if need.origin == "feedback" and need.requirement is not None:
        await _run_feedback(ctx)
        return
    if need.requirement is not None:
        req = need.requirement if isinstance(need.requirement, CodeRequirement) else \
            CodeRequirement.from_dict(need.requirement)
        req.origin = "runtime"
        need.origin = "runtime"
        ctx.requirement = req
        if await _step(_R2, ctx):
            return
        await _R6.run(ctx)
        if ctx.issues:
            ctx.finish("failed", "The stored requirement is no longer valid: " + "; ".join(ctx.issues)[:800])
            return
        await _R7.run(ctx)
        await _R7b.run(ctx)
        await _R8.run(ctx)
        _settle(ctx)
        return

    for layer in (_R1, _R2, _R3):
        if await _step(layer, ctx):
            if ctx.resolution.status == "reused":
                await _R8.run(ctx)
            return
    while True:
        ctx.smoke_problems = []
        if await _step(_R4, ctx):
            return
        await _R5.run(ctx)
        await _R6.run(ctx)
        if not ctx.issues:
            if await _step(_R4b, ctx):
                return
        if not ctx.issues:
            await _R7.run(ctx)
            await _R7b.run(ctx)
        if not ctx.issues:
            break
        if ctx.reauthors >= MAX_REAUTHORS:
            if ctx.smoke_problems:
                await _R8.run(ctx)  # the spec was sound; the code was not
                _settle(ctx)
                return
            ctx.finish("failed", "The specification could not be made implementable: " + "; ".join(ctx.issues)[:800],
                       issues=list(ctx.issues))
            _settle(ctx)
            return
        ctx.reauthors += 1
    await _R8.run(ctx)
    _settle(ctx)


async def _run_feedback(ctx: RequirementContext) -> None:
    need = ctx.need
    ctx.requirement = need.requirement if isinstance(need.requirement, CodeRequirement) else \
        CodeRequirement.from_dict(need.requirement)
    if await _step(_R2, ctx):
        return
    await feedback_mod.revise_for_feedback(ctx)
    fb = ctx.requirement.feedback if isinstance(ctx.requirement.feedback, dict) else {}
    for attempt in range(1, MAX_FEEDBACK_BUILDS + 1):
        ctx.issues = []
        ctx.smoke_problems = []
        await _R6.run(ctx)
        if ctx.issues:
            ctx.finish("failed", "The rebuild request is not a valid specification: " + "; ".join(ctx.issues)[:800])
            return
        await _R7.run(ctx)
        build = ctx.build or {}
        if build.get("status") == "spec_invalid":
            reasons = ctx.issues or [str(build.get("message"))]
            ctx.finish("failed", "The tool service rejected the rebuild: " + "; ".join(reasons)[:800])
            return
        await _R7b.run(ctx)
        if ctx.smoke_problems and attempt < MAX_FEEDBACK_BUILDS:
            prev = str(fb.get("runtime_error") or "")
            fb["runtime_error"] = (prev + "\nThe last rebuilt version also failed: "
                                   + "; ".join(ctx.smoke_problems))[:4000]
            ctx.requirement.feedback = fb
            continue
        break
    await _R8.run(ctx)


def _settle(ctx: RequirementContext) -> None:
    res = ctx.resolution
    if res is None or res.status not in ("failed",):
        return
    res.rolled_back = res.rolled_back or bool((ctx.build or {}).get("rolled_back"))
    valid = ctx.valid_requirement
    if valid is not None and (ctx.smoke_problems or (ctx.build or {}).get("status") in ("failed", "error")):
        retry = copy.deepcopy(valid)
        corrected = (ctx.build or {}).get("corrected_examples")
        if corrected:
            retry.examples = [e for e in corrected if isinstance(e, dict)] or retry.examples
        res.retry_requirement = retry


async def resolve_code_needs(needs: List[CodeNeed], client: Any = None,
                             on_event: Optional[Callable[[Dict[str, Any]], Any]] = None, concurrency: int = 3,
                             code_check: Any = None) -> List[CodeResolution]:
    from app import progress

    client = client or _default_client()
    catalogue = await _catalogue()
    gate = asyncio.Semaphore(max(1, int(concurrency or 3)))
    n = len(needs)

    async def one(i: int, need: CodeNeed) -> CodeResolution:
        name = need.name_hint or (need.capability or {}).get("name") or need.intent[:40]

        def tagged(event: Dict[str, Any]) -> Any:
            if on_event is None:
                return None
            return on_event({**(event or {}), "need_index": i, "need_name": name,
                             "capability_id": (need.capability or {}).get("id")})

        async with gate:
            with progress.part(i, n, f"Building {need.purpose} {name}"):
                res = await resolve_code_need(need, client=client, on_event=tagged, catalogue=catalogue,
                                              code_check=code_check)
        if res.status in ("built", "pending_approval") and res.name:
            catalogue.append({"name": res.name, "purpose": need.purpose, "status": "pending",
                              "output_schema": res.output_schema})
        return res

    return list(await asyncio.gather(*(one(i, nd) for i, nd in enumerate(needs))))
