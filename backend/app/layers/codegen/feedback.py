"""Rebuild from an error: before rebuilding, the stored specification is revised to say
what the user asked (route ``spec_revision``), and the user's instructions become a
checklist of directives the tool service puts at the top of the generation prompt.

The old rebuild sent the spec unchanged; its worked examples then contradicted the
user's instruction and won. Output fields are read by later steps by name, so only the
user may remove one.
"""
from __future__ import annotations

import copy
import json
import logging
from typing import Any, Dict, List, Optional

from app.layers.codegen.preflight import fix_types

logger = logging.getLogger(__name__)

_REVISABLE = ("description", "kind", "input_schema", "output_schema", "examples", "api_details", "http_fixtures",
              "secrets")
_MAX_DIRECTIVES = 12


def _dump(value: Any, limit: int = 12000) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, indent=1)[:limit]


def user_prompt(req: Any, feedback: Dict[str, Any], expected_output: Any = None) -> str:
    parts = ["## Current specification\n" + _dump(req.as_request() if hasattr(req, "as_request") else req)]
    if feedback.get("runtime_error"):
        parts.append("## Error seen at run time\n" + str(feedback["runtime_error"])[:4000])
    if feedback.get("comment"):
        parts.append("## The user's instructions (authoritative)\n" + str(feedback["comment"])[:4000])
    if feedback.get("failing_input") is not None:
        parts.append("## Input it failed on (the rebuilt version must succeed on it)\n"
                     + _dump(feedback["failing_input"], 4000))
    if expected_output is None:
        expected_output = feedback.get("expected_output")
    if expected_output is not None:
        parts.append("## Output the user says it should have produced for that input\n" + _dump(expected_output, 4000))
    code = feedback.get("previous_code") or feedback.get("code")
    if code:
        parts.append("## The code that failed (context only)\n" + str(code)[:8000])
    return "\n\n".join(parts)


def _validate(instance: Any, schema: Dict[str, Any]) -> List[str]:
    try:
        from jsonschema import Draft202012Validator
    except ImportError:  # pragma: no cover
        return []
    try:
        return [e.message for e in Draft202012Validator(schema).iter_errors(instance)][:3]
    except Exception as exc:  # noqa: BLE001
        return [str(exc)[:200]]


def check_revision(original: Dict[str, Any], revised: Dict[str, Any], user_comment: str = "") -> List[str]:
    problems: List[str] = []
    try:
        from jsonschema import Draft202012Validator
    except ImportError:  # pragma: no cover
        Draft202012Validator = None  # type: ignore
    for key in ("input_schema", "output_schema"):
        schema = revised.get(key)
        if schema and Draft202012Validator is not None:
            try:
                Draft202012Validator.check_schema(fix_types(schema))
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{key} is not a valid JSON Schema: {getattr(exc, 'message', exc)}")
    before = set(((original.get("output_schema") or {}).get("properties") or {}).keys())
    after = set(((revised.get("output_schema") or original.get("output_schema") or {}).get("properties") or {}))
    comment = (user_comment or "").lower()
    removed = [f for f in before - after if f.lower() not in comment]
    if removed:
        problems.append(f"output field(s) removed without being asked: {', '.join(sorted(removed))}")
    old_n = sum(1 for e in original.get("examples") or [] if isinstance(e, dict) and e.get("output") is not None)
    new_examples = revised.get("examples") if "examples" in revised else original.get("examples")
    new_n = sum(1 for e in new_examples or [] if isinstance(e, dict) and e.get("output") is not None)
    if new_n < old_n:
        problems.append("the revision dropped worked examples")
    ins = fix_types(revised.get("input_schema") or original.get("input_schema") or {})
    outs = fix_types(revised.get("output_schema") or original.get("output_schema") or {})
    for i, ex in enumerate(new_examples or [], 1):
        if not isinstance(ex, dict) or not isinstance(ex.get("input"), dict):
            problems.append(f"example {i} has no input object")
            continue
        errs = _validate(ex["input"], ins) if ins else []
        if errs:
            problems.append(f"example {i} input breaks input_schema: {'; '.join(errs)}")
        if outs and ex.get("output") is not None:
            loose = {k: v for k, v in outs.items() if k != "required"}
            errs = _validate(ex["output"], loose)
            if errs:
                problems.append(f"example {i} output breaks output_schema: {'; '.join(errs)}")
    return problems


def directives_from(raw: Any, comment: str = "", error: str = "") -> List[str]:
    out: List[str] = []
    for d in raw if isinstance(raw, list) else []:
        text = str(d or "").strip()[:500]
        if text and text not in out:
            out.append(text)
    if not out:
        if comment:
            out.append(str(comment).strip()[:500])
        if error:
            out.append(f"Make sure this run-time error cannot happen again: {str(error)[:400]}")
    return out[:_MAX_DIRECTIVES]


async def revise_for_feedback(ctx: Any, expected_output: Any = None) -> bool:
    """Revises ``ctx.requirement`` from the user's feedback. Never raises."""
    from app import llm_routes
    from app.core.decision import decide, parse_json
    from app.prompts_codegen import SPEC_REVISION_SYSTEM

    req = ctx.requirement
    feedback = req.feedback if isinstance(req.feedback, dict) else {}
    if not isinstance(req.feedback, dict):
        req.feedback = feedback = {"comment": " ".join(str(f) for f in req.feedback or []) if req.feedback else ""}
    comment = str(feedback.get("comment") or "")
    error = str(feedback.get("runtime_error") or "")
    if not comment and not error:
        return False
    ctx.emit("author", "revising the specification to follow your instructions")
    noun = "workflow activity" if req.purpose == "activity" else "agent tool"
    data: Optional[Dict[str, Any]] = None
    try:
        raw = await decide(ctx.client, llm_routes.route_for("spec_revision"),
                           SPEC_REVISION_SYSTEM.replace("<<NOUN>>", noun), user_prompt(req, feedback, expected_output),
                           phase="spec_revision")
        parsed = parse_json(raw)
        data = parsed if isinstance(parsed, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("spec revision failed: %s", exc)
    feedback["directives"] = directives_from((data or {}).get("directives"), comment, error)
    revised = (data or {}).get("specification")
    if not isinstance(revised, dict):
        ctx.emit("author", "kept the stored specification; your instructions go to the code generator as a checklist")
        return False
    original = req.as_request()
    clean = {k: v for k, v in revised.items() if k in _REVISABLE and v not in ("", None)
             and (k not in ("examples", "http_fixtures", "secrets") or isinstance(v, list))}
    problems = check_revision(original, clean, comment)
    if problems:
        ctx.emit("author", f"kept the stored specification — the revision did not check out ({'; '.join(problems)[:400]})")
        return False
    for k, v in clean.items():
        setattr(req, k, fix_types(copy.deepcopy(v)) if k.endswith("_schema") else copy.deepcopy(v))
    changed = bool((data or {}).get("contract_changed"))
    reason = str((data or {}).get("reasoning") or "")[:300]
    ctx.emit("author", "specification revised" + (" — inputs/outputs changed" if changed else "")
             + (f": {reason}" if reason else ""))
    return True
