"""Typed agent outputs.

An agent step with ``config.output_schema`` must return exactly that record. The
prompt asks for it, the answer is validated, and a mismatched answer is converted
(not rewritten) with Gemini's schema-constrained output. The tool loop itself is not
constrained: only the final answer is converted, with at most two model calls.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.services.workflow_engine.output_contracts import extract_json_object

logger = logging.getLogger(__name__)

_CONVERT_SYSTEM = (
    "You convert an agent's answer into one JSON object that matches a schema. Use only the values the answer "
    "contains — never invent figures, names or reasons. Copy text values verbatim where the schema asks for text. "
    "Put each value under the field the schema names; convert units only when the answer states them explicitly. "
    "A required field the answer has no value for is null. Return only the JSON object."
)


def schema_instruction(schema: Dict[str, Any]) -> str:
    text = json.dumps(schema, indent=2, ensure_ascii=False)[:8000]
    return ("OUTPUT FORMAT (required): later steps read your result field by field. End your answer with ONE JSON "
            "object in a ```json block that matches this JSON Schema exactly — the same field names, nesting and "
            "types, every required field present:\n" + text)


def top_fields(schema: Optional[Dict[str, Any]]) -> List[str]:
    props = (schema or {}).get("properties") if isinstance(schema, dict) else None
    return list(props.keys()) if isinstance(props, dict) else []


def problems(value: Any, schema: Optional[Dict[str, Any]], limit: int = 8) -> List[str]:
    if not isinstance(schema, dict) or not schema:
        return []
    try:
        from jsonschema import Draft202012Validator

        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(value), key=lambda e: list(e.path))
    except Exception:  # noqa: BLE001 - no validator, or an unusable schema
        return []
    out = []
    for err in errors[:limit]:
        path = ".".join(str(p) for p in err.path) or "answer"
        out.append(f"{path}: {err.message}")
    return out


def _content(response: Any) -> str:
    try:
        msg = response.choices[0].message
        content = msg.content if not isinstance(msg, dict) else msg.get("content")
    except (AttributeError, IndexError, KeyError, TypeError):
        return ""
    if isinstance(content, list):
        return "".join(c.get("text", "") if isinstance(c, dict) else str(getattr(c, "text", c)) for c in content)
    return content or ""


def conform(client: Any, step_id: str, answer: Any, parsed: Any, schema: Dict[str, Any]) -> Tuple[Any, List[str]]:
    original = problems(parsed, schema) if parsed is not None else ["answer: no JSON object found"]
    if parsed is not None and not original:
        return parsed, []
    if client is None:
        return (parsed if parsed is not None else answer), original
    from app.config import settings

    text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False, default=str)
    user = ("SCHEMA:\n" + json.dumps(schema, ensure_ascii=False)[:8000] + "\n\nANSWER:\n" + text[:20000])
    messages = [{"role": "system", "content": _CONVERT_SYSTEM}, {"role": "user", "content": user}]
    formats = [
        {"type": "json_schema", "json_schema": {"name": "step_output", "schema": schema, "strict": True}},
        {"type": "json_object"},
    ]
    for fmt in formats:
        try:
            resp = client.chat.complete(model=settings.ORCHESTRATOR_MODEL, messages=messages, temperature=0,
                                        response_format=fmt)
        except Exception as exc:  # noqa: BLE001 - strict refusal or transient: try the next mode
            logger.info("step %s: output conversion (%s) failed: %s", step_id, fmt["type"], exc)
            continue
        reply = _content(resp)
        try:
            value = json.loads(reply)
        except (ValueError, TypeError):
            value = extract_json_object(reply)
        if isinstance(value, dict):
            left = problems(value, schema)
            note = "converted to the output schema" + (f"; still: {'; '.join(left)}" if left else "")
            return value, [note]
    return (parsed if parsed is not None else answer), original
