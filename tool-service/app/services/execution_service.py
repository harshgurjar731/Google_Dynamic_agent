"""Run a stored tool or activity version.

Order: resolve → coerce → required check → schema check → secrets → load and
run → file write → output check → fallback → serialisability. Failures come
back as error envelopes, never as invented answers. Activities never get the
LLM fallback; for agent tools it is opt-in and labelled "degraded".

Generated code runs in this process (through `registry.load`), without the
sandbox's limits.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional

import jsonschema
from sqlalchemy.orm import Session

from app import metrics
from app.config import settings
from app.services.llm_fallback import llm_fallback
from app.synthesis import registry
from app.synthesis.profiles import get_profile
from app.synthesis.verifiers import validate_against

logger = logging.getLogger(__name__)

DOCUMENTS_DIR = "/app/documents"
_TRUE = {"true", "yes", "y", "1", "on"}
_FALSE = {"false", "no", "n", "0", "off"}
_CURRENCY = "$£€¥₹"


def _types(definition: dict[str, Any]) -> list[str]:
    t = definition.get("type")
    if isinstance(t, list):
        return [x for x in t if isinstance(x, str)]
    return [t] if isinstance(t, str) else []


def _numeric_text(value: str) -> Optional[str]:
    text = value.strip().replace(",", "")
    sign = ""
    if text[:1] in "+-":
        sign, text = text[0], text[1:]
    if text[:1] and text[0] in _CURRENCY:
        text = text[1:].strip()
    return sign + text if text else None


def _coerce_value(value: Any, definition: Any, lenient: bool) -> Any:
    if not isinstance(definition, dict):
        return value
    types = _types(definition)
    if isinstance(value, str):
        stripped = value.strip()
        if ("object" in types and stripped.startswith("{")) or ("array" in types and stripped.startswith("[")):
            try:
                parsed = json.loads(stripped)
                if ("object" in types and isinstance(parsed, dict)) or ("array" in types and isinstance(parsed, list)):
                    value = parsed
            except ValueError:
                pass
        if isinstance(value, str) and ("number" in types or "integer" in types) and "string" not in types:
            text = _numeric_text(value)
            if text is not None:
                try:
                    num = float(text)
                    if "integer" in types and num.is_integer():
                        value = int(num)
                    elif "number" in types:
                        value = int(num) if num.is_integer() and "." not in text and "e" not in text.lower() else num
                except ValueError:
                    pass
        if lenient and isinstance(value, str) and "boolean" in types:
            low = value.strip().lower()
            if low in _TRUE:
                value = True
            elif low in _FALSE:
                value = False
    if isinstance(value, float) and not isinstance(value, bool) and "integer" in types and value.is_integer():
        value = int(value)
    if lenient:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and types == ["string"]:
            value = str(value)
        enum = definition.get("enum")
        if isinstance(value, str) and isinstance(enum, list) and value not in enum:
            match = [e for e in enum if isinstance(e, str) and e.lower() == value.strip().lower()]
            if match:
                value = match[0]
    if isinstance(value, dict) and isinstance(definition.get("properties"), dict):
        value = {k: _coerce_value(v, definition["properties"].get(k), lenient) for k, v in value.items()}
    if isinstance(value, list) and isinstance(definition.get("items"), dict):
        value = [_coerce_value(v, definition["items"], lenient) for v in value]
    return value


def coerce_arguments(arguments: dict[str, Any], schema: dict[str, Any], lenient: bool) -> dict[str, Any]:
    props = (schema or {}).get("properties") or {}
    required = set((schema or {}).get("required") or [])
    out: dict[str, Any] = {}
    for key, value in (arguments or {}).items():
        if value is None and key not in required:
            continue  # the code's own default applies
        out[key] = _coerce_value(value, props.get(key), lenient)
    return out


def _argument_problem(schema: dict[str, Any], args: dict[str, Any]) -> Optional[str]:
    try:
        jsonschema.validate(args, schema)
    except jsonschema.ValidationError as e:
        path = "/".join(str(p) for p in e.path)
        return f"{path or 'arguments'}: {e.message}"
    except jsonschema.SchemaError:
        return None
    return None


def _error(error_type: str, message: str, detail: Any = None) -> dict[str, Any]:
    return {"status": "error", "error_type": error_type, "message": message, "detail": detail}


def _is_failure(result: Any) -> bool:
    if isinstance(result, dict):
        status = result.get("status")
        if status in ("error", "failed"):
            return True
        return status is None and "error" in result
    if isinstance(result, str):
        return result.strip().lower().startswith(("error", "failed"))
    return False


def _needs_file_write(result: Any) -> bool:
    return isinstance(result, dict) and bool(result.get("_needs_file_write"))


def _handle_file_write(result: dict[str, Any]) -> dict[str, Any]:
    filename = os.path.basename(str(result.get("filename") or "document.md"))
    try:
        os.makedirs(DOCUMENTS_DIR, exist_ok=True)
        with open(os.path.join(DOCUMENTS_DIR, filename), "w", encoding="utf-8") as fh:
            fh.write(str(result.get("content") or ""))
    except OSError as e:
        return _error("unexpected_error", f"Could not write the document: {e}")
    out = {k: v for k, v in result.items() if k not in ("_needs_file_write", "content")}
    base = os.environ.get("PUBLIC_DOCUMENTS_BASE_URL", "").rstrip("/")
    if base:
        out["download_url"] = f"{base}/{filename}"
    return out


def _degraded(name: str, description: str, args: dict[str, Any], original: Any) -> Optional[dict[str, Any]]:
    reason = original.get("message") if isinstance(original, dict) else str(original)
    data = llm_fallback(name, description, {k: v for k, v in args.items() if k != "_secrets"}, str(reason))
    if "error" in data and len(data) == 1:
        return None
    metrics.incr("execute.fallback")
    return {
        "status": "degraded",
        "data": data,
        "source": "llm_fallback",
        "message": f"{name} failed ({str(reason)[:200]}); this answer was written by a language model and is not verified.",
        "original_error": original,
    }


def execute_tool(
    db: Session,
    tool_name: str,
    arguments: Optional[dict[str, Any]] = None,
    version: Optional[int] = None,
    secrets: Optional[dict[str, str]] = None,
    secret_names: Optional[list[str]] = None,
    vault: bool = False,
) -> dict[str, Any]:
    name, pinned = registry.parse_ref(tool_name)
    version = version if version is not None else pinned
    record = registry.resolve(db, name, version)
    what = f"'{name}'" + (f" v{version}" if version is not None else "")
    if record is None:
        return {"error": f"Tool {what} does not exist. It was never synthesised, or synthesis failed.",
                "reason": "not_found"}
    if record.status != "approved":
        return {"error": f"Tool '{name}' v{record.version_no} is '{record.status}', not approved.",
                "reason": "not_registered"}

    spec = registry.spec_of(record)
    profile = get_profile(record.purpose)
    policy = profile.runtime_policy()
    schema = spec.input_schema or {"type": "object", "properties": {}}
    args = coerce_arguments(arguments or {}, schema, policy.lenient_inputs)
    missing = [r for r in schema.get("required") or [] if r not in args]
    if missing:
        return {"error": f"Tool '{name}' requires {', '.join(missing)}, which were not supplied.",
                "reason": "bad_arguments"}
    problem = _argument_problem(schema, args)
    if problem:
        return {"error": f"Invalid arguments for '{name}': {problem}", "reason": "bad_arguments"}

    if spec.secrets:
        given = dict(secrets or {})
        looked_up = set(secret_names or []) | set(given)
        allow = settings.secrets_allowlist
        values: dict[str, str] = {}
        for sname in spec.secrets:
            if sname in given:
                values[sname] = given[sname]
            elif sname in allow and os.environ.get(sname):
                values[sname] = os.environ[sname]
        if vault and any(s not in looked_up and s not in values for s in spec.secrets):
            return {"error": f"Tool '{name}' needs secrets: {', '.join(spec.secrets)}",
                    "reason": "secrets_required", "secrets": list(spec.secrets)}
        args["_secrets"] = values

    try:
        run_fn = registry.load(record)
    except Exception as e:  # noqa: BLE001
        return {"error": f"Tool '{name}' v{record.version_no} could not be loaded: {e}", "reason": "not_registered"}

    metrics.incr(f"execute.{record.purpose or 'tool'}")
    try:
        result = run_fn(**args)
    except Exception as e:  # noqa: BLE001
        metrics.incr(f"execute.{record.purpose or 'tool'}.crash")
        logger.warning("tool %s v%s crashed: %s", name, record.version_no, e)
        result = _error("runtime_crash", f"{type(e).__name__}: {e}")

    if _needs_file_write(result):
        result = _handle_file_write(result)

    if policy.validate_output and isinstance(result, dict) and result.get("status") == "success":
        out_schema = registry.output_schema_of(record)
        if out_schema:
            problem = validate_against(out_schema, result.get("data"))
            if problem:
                result = _error("contract_violation",
                                f"'{name}' returned data that breaks its output schema: {problem}",
                                {"data": result.get("data")})

    if _is_failure(result) and policy.allow_fallback:
        degraded = _degraded(name, spec.description, args, result)
        if degraded is not None:
            result = degraded

    try:
        json.dumps(result)
    except (TypeError, ValueError):
        result = _error("unexpected_error", f"'{name}' returned a value that is not JSON-serialisable",
                        repr(result)[:500])

    return {"result": result, "tool_name": name, "version": record.version_no}


def warm_cache(db: Session) -> int:
    return registry.warm(db)
