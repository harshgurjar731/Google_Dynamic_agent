"""Requirement profiles: how authoring an agent tool differs from authoring a workflow
activity (authoring prompt, catalogue match, contract rules), plus the activity contract
helpers: data-contract enforcement, null normalisation, dropping composed text and
refusing renamed fields.

Lessons kept here: dropping one bad example instead of re-authoring saves 50–70 s; an
optional ``"email": null`` in an example sent 3 of 6 specs back to their authors (null
now means absent); no code reproduces a sentence word for word, so prose is not
compared; a unit-suffix rename forced an error-prone mapping in the workflow.
"""
from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.prompts_codegen import ACTIVITY_SPEC_SYSTEM, TOOL_SPEC_SYSTEM

logger = logging.getLogger(__name__)

_PROSE_WORDS = 6
_UNIT_SUFFIXES = ("gbp", "usd", "eur", "inr", "pct", "percent", "percentage", "amount", "value", "num", "number",
                  "count", "qty", "months", "days", "years")


def snake(text: Any) -> str:
    s = re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", str(text or "").lower())).strip("_")
    if s and not s[0].isalpha():
        s = f"f_{s}"
    return s[:64]


def _dump(value: Any, limit: int = 6000) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)[:limit]


def _validate(instance: Any, schema: Dict[str, Any]) -> List[str]:
    try:
        from jsonschema import Draft202012Validator
    except ImportError:  # pragma: no cover
        return []
    try:
        return [f"{'/'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message}"
                for e in Draft202012Validator(schema).iter_errors(instance)]
    except Exception as exc:  # noqa: BLE001
        return [str(exc)[:200]]


class RequirementProfile:
    purpose = "tool"
    noun = "agent tool"
    author_system = TOOL_SPEC_SYSTEM

    def in_catalogue(self, tool: Dict[str, Any]) -> bool:
        return ((tool.get("purpose") or "tool") == self.purpose and (tool.get("status") or "approved") == "approved"
                and tool.get("is_active", True) is not False)

    def context_blocks(self, need: Any) -> List[str]:
        return []

    def author_user(self, need: Any, normalised: Optional[Dict[str, Any]], issues: Optional[List[str]] = None,
                    previous: Any = None) -> str:
        parts = [f"## Need\n{need.intent or (normalised or {}).get('summary') or ''}"]
        if need.guidance:
            parts.append(f"## Guidance from the user (follow it; it overrides the need where they conflict)\n"
                         f"{need.guidance}")
        if need.goal:
            parts.append(f"## Wider goal\n{need.goal}")
        if normalised:
            parts.append(f"## Structured need\n{_dump(normalised, 4000)}")
        if need.draft:
            parts.append(f"## Draft from the caller (refine it; do not trust it blindly)\n{_dump(need.draft, 6000)}")
        parts += [b for b in self.context_blocks(need) if b]
        if getattr(need, "industry_knowledge", None):
            try:
                from app.knowledge.industry import render_for_code

                text = render_for_code(need.industry_knowledge, refs=True)
                if text:
                    parts.append(text)
            except Exception as exc:  # noqa: BLE001
                logger.debug("industry knowledge not rendered: %s", exc)
        if issues:
            prev = _dump(previous.as_request() if hasattr(previous, "as_request") else previous, 8000) \
                if previous is not None else ""
            parts.append("## Your previous specification was rejected\n" + (f"{prev}\n\n" if prev else "")
                         + "Fix these problems:\n" + "\n".join(f"- {i}" for i in issues))
        return "\n\n".join(parts)

    def bind_contract(self, need: Any, req: Any) -> List[str]:
        props = (req.input_schema or {}).get("properties") or {}
        missing = [k for k, v in props.items() if not isinstance(v, dict) or not str(v.get("description") or "").strip()]
        if missing:
            return ["every parameter needs a description an agent can choose values from; missing for: "
                    + ", ".join(missing)]
        return []

    def preflight(self, need: Any, req: Any) -> List[str]:
        return []


class ActivityRequirementProfile(RequirementProfile):
    purpose = "activity"
    noun = "workflow activity"
    author_system = ACTIVITY_SPEC_SYSTEM

    def context_blocks(self, need: Any) -> List[str]:
        out = []
        cap = need.capability or {}
        if cap:
            out.append("## Capability this activity implements\n" + _dump(cap, 4000)
                       + "\nThe output_schema must contain every name in \"outputs\".")
        contract = need.contract or {}
        if contract.get("input_schema") or contract.get("output_schema"):
            out.append("## DATA CONTRACT (mandatory — the workflow is built to it)\n"
                       f"input_schema (exactly):\n{_dump(contract.get('input_schema'))}\n\n"
                       f"output_schema (exactly):\n{_dump(contract.get('output_schema'))}")
        if need.upstream:
            text = "## Steps that feed it\n" + _dump(need.upstream, 6000)
            if any(u.get("output_schema") for u in need.upstream if isinstance(u, dict)):
                text += ("\nUse the exact field names these steps return; never rename them (no unit suffixes, no "
                         "synonyms).")
            out.append(text)
        if need.downstream:
            out.append("## Steps that read its output\n" + _dump(need.downstream, 4000))
        return out

    def bind_contract(self, need: Any, req: Any) -> List[str]:
        issues = _hold_to_contract(need, req)
        normalise_example_nulls(req)
        props = (req.output_schema or {}).get("properties") or {}
        if not props:
            issues.append("output_schema must declare the fields later steps read")
        wanted = [o for o in ((need.capability or {}).get("outputs") or []) if o]
        missing = [o for o in wanted if o not in props]
        if props and missing:
            issues.append("output_schema is missing the capability outputs later steps will reference: "
                          f"{', '.join(missing)} (present: {', '.join(props)})")
        issues += _renamed_upstream_fields(need, req)
        drop_composed_text(req)
        with_outputs = [e for e in req.examples or [] if e.get("output") is not None]
        need_n = 1 if req.kind == "http" else 2
        if len(with_outputs) < need_n:
            issues.append(f"give at least {need_n} worked example{'s' if need_n > 1 else ''} with exact outputs")
        if req.side_effects in ("write", "delete"):
            issues.append("an activity may not write or delete; that belongs to a connector step")
        return issues


def _hold_to_contract(need: Any, req: Any) -> List[str]:
    contract = getattr(need, "contract", None) or {}
    ins, outs = contract.get("input_schema"), contract.get("output_schema")
    if not ins and not outs:
        return []
    if ins:
        req.input_schema = copy.deepcopy(ins)
    if outs:
        req.output_schema = copy.deepcopy(outs)
    good, bad = [], []
    for i, ex in enumerate(req.examples or [], 1):
        problems = []
        if ins:
            problems += [("input", p) for p in _validate(ex.get("input"), ins)]
        if outs and ex.get("output") is not None:
            for p in _validate(ex.get("output"), outs):
                if "is a required property" in p:
                    continue  # a missing required output field is tolerated
                problems.append(("output", p))
        (bad if problems else good).append((i, ex, problems))
    need_n = 1 if req.kind == "http" else 2
    if bad and len([g for g in good if g[1].get("output") is not None]) >= need_n:
        req.examples = [g[1] for g in good]
        return []
    issues = []
    for i, _ex, problems in bad:
        for part, p in problems:
            where, _, msg = p.partition(": ")
            issues.append(f"worked example {i} {part} does not match the data contract at {where}: {msg}")
    return issues[:6]


def normalise_example_nulls(req: Any) -> None:
    from app.services.workflow_engine.conform import drop_optional_nulls_deep

    for ex in req.examples or []:
        notes: List[str] = []
        if isinstance(ex.get("input"), dict) and req.input_schema:
            ex["input"] = drop_optional_nulls_deep(ex["input"], req.input_schema, notes)
        if isinstance(ex.get("output"), dict) and req.output_schema:
            ex["output"] = drop_optional_nulls_deep(ex["output"], req.output_schema, notes)


def _strings_in(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings_in(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings_in(v)]
    return []


def _enum_values(schema: Any) -> set:
    out = set()
    if isinstance(schema, dict):
        for v in schema.get("enum") or []:
            out.add(str(v))
        for v in schema.values():
            out |= _enum_values(v)
    elif isinstance(schema, list):
        for v in schema:
            out |= _enum_values(v)
    return out


def drop_composed_text(req: Any) -> List[str]:
    enums = _enum_values(req.output_schema)
    dropped: List[str] = []

    def prose(text: str, inputs: List[str]) -> bool:
        return (len(text.split()) >= _PROSE_WORDS and text not in enums
                and not any(text.strip() == i.strip() for i in inputs))

    def walk(value: Any, path: str, inputs: List[str]) -> Any:
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if isinstance(v, str) and prose(v, inputs):
                    dropped.append(f"{path}.{k}")
                    continue
                out[k] = walk(v, f"{path}.{k}", inputs)
            return out
        if isinstance(value, list):
            return [walk(v, f"{path}[{i}]", inputs) for i, v in enumerate(value)
                    if not (isinstance(v, str) and prose(v, inputs))]
        return value

    for i, ex in enumerate(req.examples or [], 1):
        if isinstance(ex.get("output"), (dict, list)):
            ex["output"] = walk(ex["output"], f"example {i} output", _strings_in(ex.get("input")))
    return dropped


def _strip_unit(name: str) -> str:
    parts = name.lower().split("_")
    while len(parts) > 1 and parts[-1] in _UNIT_SUFFIXES:
        parts.pop()
    return "_".join(parts)


def _renamed_upstream_fields(need: Any, req: Any) -> List[str]:
    if (getattr(need, "contract", None) or {}).get("input_schema"):
        return []
    upstream_fields: List[str] = []
    for u in need.upstream or []:
        schema = (u or {}).get("output_schema") or {}
        for name, prop in (schema.get("properties") or {}).items():
            upstream_fields.append(name)
            if isinstance(prop, dict) and prop.get("type") == "object":
                upstream_fields += list((prop.get("properties") or {}).keys())
    if not upstream_fields:
        return []
    renamed = []
    for name, prop in ((req.input_schema or {}).get("properties") or {}).items():
        names = [name]
        if isinstance(prop, dict) and prop.get("type") == "object":
            names = list((prop.get("properties") or {}).keys())  # containers are compared one level down
        for n in names:
            if n in upstream_fields:
                continue
            match = next((u for u in upstream_fields if _strip_unit(u) == _strip_unit(n) and u != n), None)
            if match:
                renamed.append(f"'{n}' (the feeding step returns '{match}')")
    if not renamed:
        return []
    return ["input_schema renames fields the feeding steps return — use their exact names: " + ", ".join(renamed)]


PROFILES = {"tool": RequirementProfile(), "activity": ActivityRequirementProfile()}


def profile_for(purpose: Optional[str]) -> RequirementProfile:
    return PROFILES.get(purpose or "tool", PROFILES["tool"])
