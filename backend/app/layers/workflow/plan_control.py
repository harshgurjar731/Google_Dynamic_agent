"""The user's control over a running plan.

Records everything the plan creates (for rollback), asks the user questions through an
interactive run, rolls back on request, reclaims what an unfinished plan left behind,
and recommends what to do when a build fails. Created items are emitted at once, so a
restart can reclaim them (``app.runs.recovery``). A rollback stops later layers through
``ctx.error`` without announcing a failure.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

CREATED_KEY = "created"
ROLLED_BACK_KEY = "plan_rolled_back"
BUILD_FAILED_OPTIONS = ["retry", "rollback", "manual"]
ACTIVITY_FAILED_OPTIONS = ["retry", "agent", "rollback", "manual"]
MESSAGE_OPTIONS = ["retry"]
MAX_MESSAGE_CHARS = 2000


def _settings() -> Any:
    from app.config import settings

    return settings


# --------------------------------------------------------------------------- recording
def record_created(ctx: Any, kind: str, ref: Any, name: str = "", **extra: Any) -> Dict[str, Any]:
    item = {"kind": kind, "ref": str(ref) if ref is not None else "", "name": name or str(ref or ""), **extra}
    ctx.metadata.setdefault(CREATED_KEY, []).append(item)
    ctx.emit("plan_item_created", {k: v for k, v in item.items() if k != "previous"})
    return item


def created(ctx: Any) -> List[Dict[str, Any]]:
    return list((getattr(ctx, "metadata", None) or {}).get(CREATED_KEY) or [])


# --------------------------------------------------------------------------- asking
def can_ask(ctx: Any) -> bool:
    q = getattr(ctx, "event_queue", None)
    return q is not None and callable(getattr(q, "ask", None))


async def ask_user(ctx: Any, kind: str, question: Dict[str, Any], options: Sequence[str],
                   default: str) -> Dict[str, Any]:
    if not can_ask(ctx):
        return {"choice": default, "by": "default"}
    payload = {**(question or {}), "created": created(ctx)}
    return await ctx.event_queue.ask(kind, payload, list(options), default)


async def ask_user_with_message(ctx: Any, kind: str, question: Dict[str, Any], options: Sequence[str],
                                default: str, message_options: Sequence[str] = MESSAGE_OPTIONS) -> Dict[str, Any]:
    if not can_ask(ctx):
        return {"choice": default, "by": "default", "message": ""}
    payload = {**(question or {}), "created": created(ctx), "message_options": list(message_options)}
    answer = await ctx.event_queue.ask(kind, payload, list(options), default)
    data = answer.get("data") if isinstance(answer.get("data"), dict) else {}
    message = str(data.get("message") or answer.get("message") or "").strip()[:MAX_MESSAGE_CHARS]
    answer["message"] = message if answer.get("choice") in message_options else ""
    return answer


async def ask_build_failed(ctx: Any, entity: str, failures: List[Dict[str, Any]], attempts: int,
                           recommend: Optional[str] = None,
                           options: Sequence[str] = BUILD_FAILED_OPTIONS) -> Dict[str, Any]:
    limit = int(getattr(_settings(), "WORKFLOW_BUILD_AUTO_ATTEMPTS", 3) or 3)
    if recommend in options:
        default = recommend
    else:
        default = "retry" if attempts < limit else "manual"
    noun = "activity(ies)" if entity == "activity" else "agent(s)"
    title = f"{len(failures)} {noun} could not be built after {attempts} attempt(s)"
    return await ask_user_with_message(ctx, "build_failed", {"title": title, "entity": entity,
                                                             "failures": failure_rows(failures),
                                                             "attempts": attempts}, options, default)


# --------------------------------------------------------------------------- rollback
async def _remove(ctx: Any, item: Dict[str, Any]) -> None:
    kind, ref = item.get("kind"), item.get("ref")
    if kind == "activity":
        from app.services.tool_resolver import tool_resolver

        res = await tool_resolver.delete_tool(ref)
        if (res or {}).get("status") != "deleted":
            raise RuntimeError((res or {}).get("detail") or (res or {}).get("error") or "the tool was not deleted")
    elif kind == "agent":
        from app.services import agent_service

        await agent_service.delete_agent(ctx.client, ref)
    elif kind == "library":
        from app.services import library_service

        await library_service.delete_library(ref)
    elif kind == "workflow":
        from app.services.workflow_engine import engine
        from app.services.workflow_engine.models import WorkflowDefinition

        previous = item.get("previous")
        if previous:
            engine.save_workflow(WorkflowDefinition.model_validate(previous))
            return
        engine.delete_workflow(ref)
        try:
            from app.workflow_revisions import store as revision_store

            revision_store.forget_workflow(ref)
        except Exception as exc:  # noqa: BLE001
            logger.debug("revision history of %s not cleared: %s", ref, exc)
        path = os.path.join(getattr(_settings(), "GENERATED_WORKFLOWS_DIR", "../generated_workflows"),
                            f"workflow_{ref}.py")
        if os.path.exists(path):
            os.remove(path)
    else:
        raise ValueError(f"Unknown created item kind: {kind}")


async def roll_back_plan(ctx: Any, reason: str = "", items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    todo = list(items if items is not None else created(ctx))
    report = []
    failed = []
    for item in reversed(todo):
        try:
            await _remove(ctx, item)
            report.append({**_public(item), "removed": True})
        except Exception as exc:  # noqa: BLE001 - each removal is independent
            logger.warning("rollback of %s %s failed: %s", item.get("kind"), item.get("ref"), exc)
            report.append({**_public(item), "removed": False, "error": str(exc)[:300]})
            failed.append(item)
    keep_ids = {id(i) for i in failed}
    remaining = [i for i in created(ctx) if i not in todo or id(i) in keep_ids]
    ctx.metadata[CREATED_KEY] = remaining
    ctx.metadata[ROLLED_BACK_KEY] = True
    ctx.emit("plan_rolled_back", {"reason": reason, "items": report})
    if failed:
        ctx.error = (f"Rolled back at your request ({reason}). {len(failed)} item(s) could not be removed — see the "
                     f"rollback report.")
    else:
        ctx.error = f"Rolled back at your request ({reason}). Everything this plan created was removed."
    return {"items": report, "failed": len(failed)}


def _public(item: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in item.items() if k != "previous"}


# --------------------------------------------------------------------------- reclaiming
def saved_workflow(items: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    return next((i for i in items or [] if i.get("kind") == "workflow"), None)


def _in_use(items: Iterable[Dict[str, Any]]) -> set:
    """Refs mentioned by any saved workflow definition; errs on keeping."""
    from app.auth.context import unscoped
    from app.services.workflow_engine import engine

    needles = {}
    for i in items or []:
        for key in (i.get("ref"), i.get("name")):
            if key and len(str(key)) >= 3:
                needles.setdefault(f"\"{key}\"", set()).add(id(i))
    used: set = set()
    if not needles:
        return used
    with unscoped():
        db = engine._Session()
        try:
            for row in db.query(engine._WorkflowRecord).all():
                text = row.definition_json or ""
                for needle, owners in needles.items():
                    if needle in text:
                        used |= owners
        finally:
            db.close()
    return used


async def reclaim_unused(ctx: Any, reason: str = "") -> Dict[str, Any]:
    items = created(ctx)
    if not items or saved_workflow(items):
        return {"removed": 0, "left": len(items), "items": []}
    try:
        used = _in_use(items)
    except Exception as exc:  # noqa: BLE001 - when unsure, keep everything
        logger.warning("in-use check failed; nothing reclaimed: %s", exc)
        return {"removed": 0, "left": len(items), "items": []}
    unused = [i for i in items if id(i) not in used]
    if not unused:
        return {"removed": 0, "left": len(items), "items": []}
    error = ctx.error
    out = await roll_back_plan(ctx, reason or "unfinished plan", unused)
    ctx.error = error  # reclaiming is housekeeping, not a user rollback
    ctx.metadata.pop(ROLLED_BACK_KEY, None)
    removed = sum(1 for r in out["items"] if r.get("removed"))
    return {"removed": removed, "left": len(items) - removed, "items": out["items"]}


# --------------------------------------------------------------------------- recommendations
def recommended_for_activities(failing: List[Dict[str, Any]], attempts: int,
                               final_statuses: Sequence[str] = ("blocked",)) -> str:
    limit = int(getattr(_settings(), "WORKFLOW_BUILD_AUTO_ATTEMPTS", 3) or 3)
    if failing and all((f.get("status") in final_statuses) for f in failing):
        return "manual"
    if attempts < limit:
        return "retry"
    if any(f.get("status") not in final_statuses and not f.get("retry_requirement") for f in failing):
        return "agent"
    return "manual"


def failure_rows(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"id": r.get("id"), "name": r.get("name"), "step": r.get("step") or r.get("capability_id"),
             "error": str(r.get("error") or "")[:600], "rolled_back": bool(r.get("rolled_back"))}
            for r in rows or []]
