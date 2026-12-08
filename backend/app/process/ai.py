"""AI help for process documents: fix one that fails its template, or draft one from prose.

It never saves. The result is re-validated and returned with the list of changes and
placeholders for a person to review, because a model restructuring a compliance
process should not be persisted on its own say-so. Placeholders are never presented
as facts.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from app.config import settings
from app.process import templates, validation

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS = 2
_MAX_INPUT_CHARS = 60000
_MAX_EXAMPLE_CHARS = 12000
_MAX_ISSUE_LINES = 120
_MAX_LIST = 200

_SYSTEM = """You edit business process documents so they match a JSON Schema template exactly.

Rules:
- Keep the user's content. Restructure, rename keys and fill structure, but do not drop facts the user wrote.
- Never invent facts: no thresholds, regulations, systems, people, numbers or policies the user did not give. Where the template needs a value you do not have, write "TODO: <what is needed>" and list the path in "placeholders".
- Ids are lower_snake_case (lowercase letters, digits, underscores). Every reference (depends_on, controls, applies_to, next_stage, actor, uses) must name an id that exists in the document.
- Follow the template's structure, required fields and allowed values exactly.

Return only JSON:
{"document": {...the complete process document...},
 "changes": ["one short line per change you made"],
 "placeholders": ["path: what the user must supply"],
 "notes": "anything the user should check, or \"\""}"""

_FIX_USER = """{placement}The process document below does not match its template. Fix every issue listed, and change nothing else.

ISSUES:
{issues}

TEMPLATE (JSON Schema):
{schema}

DOCUMENT:
{document}"""

_DRAFT_USER = """{placement}Write a process document that matches the template, from the description below. Use only what the description says; put "TODO: …" wherever the template needs something it does not say.

TEMPLATE (JSON Schema):
{schema}

A COMPLETE EXAMPLE OF THE FORMAT (for structure only — do not copy its content):
{example}

DESCRIPTION:
{text}"""

_RETRY_USER = """Your document still has these issues. Fix them and return the full JSON again.

ISSUES:
{issues}

DOCUMENT:
{document}"""


def _issues_text(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    for i in (report.get("issues") or [])[:_MAX_ISSUE_LINES]:
        line = f"- [{i.get('severity')}] {i.get('path')}: {i.get('message')}"
        if i.get("expected"):
            line += f" Expected: {i['expected']}."
        if i.get("fix"):
            line += f" Fix: {i['fix']}"
        lines.append(line)
    return "\n".join(lines) or "- (none)"


def _placement_text(concept_id: Optional[str]) -> str:
    if not concept_id:
        return ""
    try:
        from app.catalog import store as cstore
        from app.process.resolver import breadcrumb

        c = cstore.get_concept(concept_id)
        if not c:
            return ""
        level = cstore.level_name(c["scheme_id"], c.get("level") or 0) if c["scheme_id"] == "process" else "domain"
        return (f"THIS DOCUMENT IS FILED UNDER: {breadcrumb(concept_id)} — it is a {level} named \"{c['label']}\". "
                "Set process.name, process.level and classification to match.\n\n")
    except Exception:  # noqa: BLE001
        return ""


def _clip(text: str, limit: int = _MAX_INPUT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + "\n… (truncated)"


async def _ask(client: Any, user: str, phase: str) -> Dict[str, Any]:
    from app.core.decision import LONG_TIMEOUT_MS, decide, parse_json

    raw = await decide(client, settings.ORCHESTRATOR_MODEL, _SYSTEM, user, phase=phase, timeout_ms=LONG_TIMEOUT_MS,
                       temperature=0.1)
    data = parse_json(raw, None)
    if not isinstance(data, dict):
        raise ValueError("The model did not return a JSON object.")
    if not isinstance(data.get("document"), dict):
        if "stages" in data or "process" in data:
            data = {"document": data, "changes": [], "placeholders": [], "notes": ""}
        else:
            raise ValueError("The model did not return a JSON object.")
    return data


def _str_list(v: Any) -> List[str]:
    return [str(x) for x in v][:_MAX_LIST] if isinstance(v, list) else []


async def _loop(client: Any, first_user: str, template: Dict[str, Any], concept_id: Optional[str],
                phase: str) -> Dict[str, Any]:
    changes: List[str] = []
    placeholders: List[str] = []
    notes: List[str] = []
    data = await _ask(client, first_user, phase)
    attempts = 1
    while True:
        doc = data["document"]
        changes += _str_list(data.get("changes"))
        placeholders += _str_list(data.get("placeholders"))
        if data.get("notes"):
            notes.append(str(data["notes"]))
        report = validation.validate(doc, template, concept_id=concept_id)
        if report["valid"] or attempts >= _MAX_ATTEMPTS:
            break
        attempts += 1
        data = await _ask(client, _RETRY_USER.format(issues=_issues_text(report),
                                                     document=_clip(json.dumps(doc, ensure_ascii=False, indent=1))),
                          phase)
    return {"document": doc, "report": validation.public_report(report), "valid": report["valid"],
            "changes": list(dict.fromkeys(changes))[:_MAX_LIST],
            "placeholders": list(dict.fromkeys(placeholders))[:_MAX_LIST],
            "notes": "\n".join(notes), "attempts": attempts}


async def fix(client: Any, raw: Any, template: Optional[Dict[str, Any]] = None,
              concept_id: Optional[str] = None) -> Dict[str, Any]:
    template = template or templates.template_for(concept_id)
    before = validation.validate(raw, template, concept_id=concept_id, max_kb=10000)
    if isinstance(raw, (bytes, bytearray)):
        text = bytes(raw).decode("utf-8", errors="replace")
    elif isinstance(raw, (dict, list)):
        text = json.dumps(raw, ensure_ascii=False, indent=1)
    else:
        text = str(raw or "")
    user = _FIX_USER.format(placement=_placement_text(concept_id), issues=_issues_text(before),
                            schema=_clip(json.dumps(template.get("schema") or {}, ensure_ascii=False), 30000),
                            document=_clip(text))
    out = await _loop(client, user, template, concept_id, "process_fix")
    out["before"] = validation.public_report(before)
    return out


async def draft(client: Any, text: str, template: Optional[Dict[str, Any]] = None,
                concept_id: Optional[str] = None) -> Dict[str, Any]:
    template = template or templates.template_for(concept_id)
    example = templates.download_payload(template, "example")
    user = _DRAFT_USER.format(placement=_placement_text(concept_id),
                              schema=_clip(json.dumps(template.get("schema") or {}, ensure_ascii=False), 30000),
                              example=_clip(json.dumps(example, ensure_ascii=False), _MAX_EXAMPLE_CHARS),
                              text=_clip(str(text or "")))
    return await _loop(client, user, template, concept_id, "process_draft")
