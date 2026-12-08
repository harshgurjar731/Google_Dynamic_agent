"""The fix plan of a Refine-with-AI turn.

1. Diagnose the failed run: failing steps, errors, inputs, failure kind, activity code.
2. Publish a plan of workflow edits, code fixes and checks.
3. Update each item live as it is carried out.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

STATUSES = ("pending", "in_progress", "completed", "failed", "skipped")
_CODE_BUDGET = 6000
_PREVIEW_BUDGET = 2000


def _plain(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    dump = getattr(obj, "model_dump", None)
    return dump() if callable(dump) else dict(getattr(obj, "__dict__", {}))


def _step_for(name: str, steps: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Match a progress entry to a step: by id, by id suffix or segment, or by tool name."""
    name = (name or "").strip()
    if not name:
        return None
    for s in steps:
        if s.get("id") == name:
            return s
    for s in steps:
        sid = s.get("id") or ""
        if name.endswith(sid) or sid in name.replace(":", " ").replace("/", " ").split():
            return s
    for s in steps:
        if (s.get("config") or {}).get("tool_name") == name:
            return s
    return None


async def _latest_execution(workflow_name: str) -> Optional[Dict[str, Any]]:
    from app.services.workflow_engine import executions

    listing = await executions.list_runs(workflow_name=workflow_name, page_size=5)
    runs = listing.get("executions") or []
    if not runs:
        return None
    latest = runs[0]
    if executions.normalise_status(latest.get("status")) not in ("FAILED", "TIMED_OUT"):
        return None
    return latest


async def _activity_record(tool_name: str, version: Any) -> Optional[Dict[str, Any]]:
    from app.services.tool_resolver import tool_resolver

    versions = await tool_resolver.get_tool_versions(tool_name)
    hit = None
    if version not in (None, ""):
        hit = next((v for v in versions if str(v.get("version")) == str(version)), None)
    if hit is None:
        hit = next((v for v in versions if v.get("is_active")), None)
    if hit is not None and not hit.get("source_code") and hit.get("id") is not None:
        full = await tool_resolver.get_tool(hit["id"])
        if full:
            hit = full
    return hit


async def diagnose(workflow_name: str, base: Any = None, execution_id: Optional[str] = None) -> Dict[str, Any]:
    """Never raises: failures give {}."""
    try:
        from app.services.workflow_engine import executions, failures

        if not execution_id:
            latest = await _latest_execution(workflow_name)
            if latest is None:
                return {}
            execution_id = latest.get("execution_id")
        detail = await executions.fetch_execution(execution_id, with_steps=True)
        if detail is None:
            return {}
        d = _plain(base) if base is not None else {}
        steps = [s for s in d.get("steps") or [] if isinstance(s, dict)]
        failed: List[Dict[str, Any]] = []
        for st in detail.steps:
            if st.internal or (st.status or "").upper() not in ("FAILED", "TIMED_OUT"):
                continue
            step = _step_for(st.name, steps) or _step_for(st.id, steps) or {}
            stype = step.get("type")
            entry: Dict[str, Any] = {"step_id": step.get("id") or st.name, "step_type": stype, "error": st.error}
            preview = st.input_preview or ""
            if preview:
                entry["input_preview"] = preview[:_PREVIEW_BUDGET]
                if len(preview) >= _PREVIEW_BUDGET or len(preview) >= 500:
                    entry["input_note"] = ("This is only the start of the input (a preview); the real value was "
                                           "longer. Do not treat it as truncated.")
            kind = failures.kind(st.error, stype)
            entry["failure_kind"] = kind
            if kind == failures.TRANSIENT:
                entry["note"] = ("NOT a fault of the workflow: this failure was transient (a timeout, rate limit or "
                                 "outage). Propose no change for this step.")
            cfg = step.get("config") or {}
            if stype == "tool" and cfg.get("tool_name"):
                entry["tool_name"] = cfg["tool_name"]
                entry["tool_version"] = cfg.get("tool_version")
                try:
                    rec = await _activity_record(cfg["tool_name"], cfg.get("tool_version"))
                except Exception:  # noqa: BLE001
                    rec = None
                if rec:
                    entry["tool_id"] = rec.get("id")
                    entry["source_code"] = (rec.get("source_code") or "")[:_CODE_BUDGET]
            failed.append(entry)
        return {"execution_id": detail.execution_id, "status": detail.status, "error": detail.error,
                "failed_steps": failed}
    except Exception as exc:  # noqa: BLE001
        logger.info("diagnosis of %s failed: %s", workflow_name, exc)
        return {}


def diagnosis_for_prompt(diagnosis: Optional[Dict[str, Any]]) -> str:
    if not diagnosis or not diagnosis.get("execution_id"):
        return "(no failed run to fix)"
    return json.dumps(diagnosis, indent=1, default=str)


# --------------------------------------------------------------------------- the plan
def _item(item_id: str, kind: str, title: str, detail: str = "", **extra: Any) -> Dict[str, Any]:
    return {"id": item_id, "kind": kind, "title": title, "detail": detail, "status": "pending", "note": None, **extra}


def _op_title(op: Dict[str, Any]) -> str:
    kind = op.get("op")
    step = op.get("step_id") or (op.get("step") or {}).get("id") or ""
    if kind == "add_step":
        where = f" after '{op['after']}'" if op.get("after") else (f" before '{op['before']}'" if op.get("before") else "")
        return f"Add step '{step}'{where}"
    if kind == "remove_step":
        return f"Remove step '{step}'"
    if kind == "update_step":
        return f"Change step '{step}'"
    if kind == "rename_step":
        return f"Rename step '{step}' to '{op.get('new_id')}'"
    if kind == "move_step":
        return f"Move step '{step}'"
    if kind == "set_next_steps":
        return f"Reconnect step '{step}'"
    if kind == "set_parallel_group":
        return "Run " + ", ".join(op.get("step_ids") or []) + (" in parallel" if op.get("group") else " in sequence")
    if kind == "set_entry_step":
        return f"Start the workflow at '{step}'"
    if kind == "update_workflow":
        return "Update the workflow description"
    if kind == "upsert_input":
        return f"Add or change input '{(op.get('input') or {}).get('name')}'"
    if kind == "remove_input":
        return f"Remove input '{op.get('name')}'"
    return str(kind)


def _spec_get(spec: Any, key: str, default: Any = None) -> Any:
    return spec.get(key, default) if isinstance(spec, dict) else getattr(spec, key, default)


def build_plan(spec: Any) -> List[Dict[str, Any]]:
    items = [_item(f"op{i}", "edit", _op_title(op), op_index=i)
             for i, op in enumerate(_spec_get(spec, "operations") or [])]
    for i, fix in enumerate(_spec_get(spec, "code_fixes") or []):
        items.append(_item(f"code{i}", "code", f"Fix the code of activity '{fix.get('tool_name')}'",
                           fix.get("change") or "", fix_index=i, step_id=fix.get("step_id")))
    items.append(_item("validate", "check", "Check the workflow still runs"))
    items.append(_item("propose", "check", "Prepare the change for your review"))
    return items


def _set_plan(spec: Any, items: List[Dict[str, Any]]) -> None:
    if isinstance(spec, dict):
        spec["plan_items"] = items
    else:
        setattr(spec, "plan_items", items)


def publish(ctx: Any, spec: Any) -> None:
    items = _spec_get(spec, "plan_items")
    if items is None:
        items = build_plan(spec)
        _set_plan(spec, items)
    diag = _spec_get(spec, "diagnosis") or {}
    ctx.emit("fix_plan", {"items": items, "diagnosis": {"execution_id": diag.get("execution_id"),
                                                         "status": diag.get("status"), "error": diag.get("error")}})


def mark(ctx: Any, spec: Any, item_id: str, status: str, note: Optional[str] = None) -> None:
    if status not in STATUSES:
        return
    items = _spec_get(spec, "plan_items") or []
    for it in items:
        if it["id"] == item_id:
            if it["status"] == status and (note is None or it.get("note") == note):
                return
            it["status"] = status
            if note is not None:
                it["note"] = note
            publish(ctx, spec)
            return


def item_for(spec: Any, op_index: Optional[int] = None, fix_index: Optional[int] = None) -> Optional[str]:
    if op_index is not None:
        return f"op{op_index}"
    if fix_index is not None:
        return f"code{fix_index}"
    return None


def clean_code_fixes(raw: Any, base: Any) -> List[Dict[str, Any]]:
    d = _plain(base) if base is not None else {}
    runs = {}
    for s in d.get("steps") or []:
        tool = (s.get("config") or {}).get("tool_name")
        if s.get("type") == "tool" and tool:
            runs.setdefault(tool, s.get("id"))
    out: List[Dict[str, Any]] = []
    seen = set()
    for fix in raw or []:
        if not isinstance(fix, dict):
            continue
        tool = fix.get("tool_name")
        change = (fix.get("change") or "").strip()
        if tool not in runs or not change or tool in seen:
            continue
        seen.add(tool)
        out.append({"tool_name": tool, "step_id": fix.get("step_id") or runs[tool],
                    "problem": (fix.get("problem") or "").strip(), "change": change})
        if len(out) >= 5:
            break
    return out
