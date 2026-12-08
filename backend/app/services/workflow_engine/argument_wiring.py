"""Wire one activity step's arguments in the visual builder.

Does what the planner's data-flow layer does: arguments that are already valid are
kept, same-name fields are bound exactly, and the rest is asked of a model — but only
references that actually resolve are accepted. Nothing is saved.
"""
from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any, Dict, List, Optional, Set

from app.services.workflow_engine.argument_shapes import (
    MISSING,
    _Context,
    _split,
    activity_contract,
    check_argument_shapes,
)
from app.services.workflow_engine.builder_context import step_neighbours

logger = logging.getLogger(__name__)

_REF_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_STEP_OUT = re.compile(r"^step_(.+?)_output$")
_MAX_USER_CHARS = 24000

_SYSTEM = """You wire the arguments of one activity step in a workflow.

You are given the step, the parameters still to wire (with their JSON schemas), which are required, what is already wired, and the data available before this step: each earlier step's output variable with its output schema, and the workflow's own inputs.

Reference syntax:
- An earlier step's output: {{step_<id>_output}} for the whole output, or {{step_<id>_output.<field>.<subfield>}} for a field inside it.
- A workflow input: {{<field>}} (top level), or {{<field>.<subfield>}}.
- A value that is a single reference keeps the referenced value's type (a record stays a record, a number stays a number). Text with references inside it is text.
- A literal (a number, true/false, a fixed string) is allowed only when the step plainly needs a constant.

Rules:
- Bind by meaning, not by name: names often differ. For example annual_income <- {{step_check_output.applicant.income}}.
- An agent or transform step without a declared schema returns text: reference it whole ({{step_<id>_output}}), never a field inside it.
- Use only paths that exist in the schemas you were given. Never invent a field or a path. If nothing available fits a parameter, leave it out and say why in notes.
- Do not change parameters that are already wired.

Reply with JSON only:
{"arguments": {"<parameter>": <value or reference>}, "notes": {"<parameter>": "<why, briefly>"}}"""


class WiringError(Exception):
    """The step cannot be wired (not an activity step, or nothing to wire)."""


def _plain(definition: Any) -> Dict[str, Any]:
    dump = getattr(definition, "model_dump", None)
    return dump(mode="json") if callable(dump) else copy.deepcopy(definition or {})


def _upstream_ids(upstream: List[Dict[str, Any]]) -> Set[str]:
    return {u["id"] for u in upstream if u.get("id") and u.get("id") != "workflow_input"}


def _reference_ok(ref: str, ctx: _Context, upstream_ids: Set[str]) -> bool:
    parts = _split(ref)
    if not parts:
        return False
    m = _STEP_OUT.match(parts[0])
    if m:
        if m.group(1) not in upstream_ids:
            return False
        if len(parts) == 1:
            return True
    # MISSING means the schema declares fields and this one is not among them: it does not resolve.
    return ctx.reference(ref) not in (None, MISSING)


def _acceptable(value: Any, ctx: _Context, upstream_ids: Set[str]) -> bool:
    if isinstance(value, str):
        return all(_reference_ok(r, ctx, upstream_ids) for r in _REF_RE.findall(value))
    if isinstance(value, dict):
        return all(_acceptable(v, ctx, upstream_ids) for v in value.values())
    if isinstance(value, list):
        return all(_acceptable(v, ctx, upstream_ids) for v in value)
    return True


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, (str, list, dict)) and not value)


def _flagged_params(issues: List[Dict[str, Any]], step_id: str) -> Set[str]:
    out: Set[str] = set()
    for i in issues or []:
        if (i.get("step_id") if isinstance(i, dict) else getattr(i, "step_id", None)) != step_id:
            continue
        field = (i.get("field") if isinstance(i, dict) else getattr(i, "field", "")) or ""
        if field.startswith("arguments."):
            out.add(field.split(".", 2)[1])
    return out


def _exact_sources(upstream: List[Dict[str, Any]]) -> Dict[str, str]:
    """Field name -> reference, from the nearest upstream step that has it (inputs last)."""
    out: Dict[str, str] = {}
    for u in upstream:
        props = ((u.get("output_schema") or {}).get("properties") or {})
        for name in props:
            if name in out:
                continue
            if u.get("id") == "workflow_input":
                out[name] = "{{" + name + "}}"
            else:
                out[name] = "{{" + f"step_{u['id']}_output.{name}" + "}}"
    return out


async def wire_arguments(definition: Any, step_id: str, catalog: Optional[Dict[str, Any]] = None,
                         client: Any = None, use_model: bool = True) -> Dict[str, Any]:
    d = _plain(definition)
    step = next((s for s in d.get("steps") or [] if s.get("id") == step_id), None)
    if step is None:
        raise WiringError(f"Step '{step_id}' is not in this workflow.")
    stype = step.get("type")
    if getattr(stype, "value", stype) != "tool":
        raise WiringError(f"Step '{step_id}' is not an activity step.")
    cfg = step.get("config") or {}
    tool = cfg.get("tool_name")
    if not tool:
        raise WiringError(f"Step '{step_id}' has no activity yet.")
    if catalog is None:
        from app.services.workflow_engine.rule_validation import _activity_catalog

        catalog = await _activity_catalog()
    contract = activity_contract(step, catalog) or {}
    params = contract.get("input") or {}
    props = params.get("properties") or {}
    if not props:
        raise WiringError(f"The activity '{tool}' declares no inputs to wire (or the tool service could not be "
                          f"reached).")
    required = list(params.get("required") or [])
    ctx = _Context(d, catalog)
    upstream, _down = step_neighbours(d, step_id=step_id, catalog=catalog)
    up_ids = _upstream_ids(upstream)

    existing = cfg.get("arguments") or cfg.get("arguments_template") or {}
    if not isinstance(existing, dict):
        existing = {}
    flagged = _flagged_params(check_argument_shapes(d, catalog), step_id)
    arguments: Dict[str, Any] = {}
    sources: Dict[str, str] = {}
    notes: Dict[str, str] = {}

    for name, value in existing.items():
        if name in props and name not in flagged and not _empty(value) and _acceptable(value, ctx, up_ids):
            arguments[name] = value
            sources[name] = "kept"

    exact = _exact_sources(upstream)
    for name in props:
        if name in arguments or name not in exact:
            continue
        if _acceptable(exact[name], ctx, up_ids):
            arguments[name] = exact[name]
            sources[name] = "exact"

    remaining = [p for p in props if p not in arguments]
    if remaining and upstream and use_model:
        try:
            from app import llm_routes
            from app.core.decision import decide, parse_json

            if client is None:
                from app.dependencies import get_ai_client

                client = get_ai_client()
            payload = {
                "step": {"id": step_id, "activity": tool, "description": step.get("description") or ""},
                "parameters_to_wire": {p: props[p] for p in remaining},
                "required": [r for r in required if r in remaining],
                "already_wired": arguments,
                "available_before_this_step": upstream,
            }
            user = json.dumps(payload, default=str)[:_MAX_USER_CHARS]
            raw = await decide(client, llm_routes.route_for("argument_wiring"), _SYSTEM, user,
                               phase="argument_wiring")
            answer = parse_json(raw, {}) or {}
            for name, value in (answer.get("arguments") or {}).items():
                if name not in remaining or _empty(value):
                    continue
                if _acceptable(value, ctx, up_ids):
                    arguments[name] = value
                    sources[name] = "model"
                else:
                    notes[name] = "The model's suggestion referenced data that does not exist here; left out."
            for name, note in (answer.get("notes") or {}).items():
                if name in props and name not in notes and name not in arguments:
                    notes[name] = str(note)
        except Exception as exc:  # noqa: BLE001 - the exact wiring stands
            logger.info("model wiring for %s failed: %s", step_id, exc)

    trial = copy.deepcopy(d)
    for s in trial.get("steps") or []:
        if s.get("id") == step_id:
            s.setdefault("config", {})["arguments"] = arguments
            s["config"].pop("arguments_template", None)
    issues = [i for i in check_argument_shapes(trial, catalog) if i.get("step_id") == step_id]
    missing = [r for r in required if r not in arguments]
    return {"arguments": arguments, "sources": sources, "notes": notes, "missing": missing, "issues": issues}
