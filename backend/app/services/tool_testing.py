"""Run one specific version of a tool or activity by hand (the Test dialog) and judge it.

Checks the expected output of a worked example and the output schema's required
fields, so a failure can go straight into a rebuild. Outcome names are what the UI
keys on: call_failed, returned_error, wrong_output, passed, succeeded.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, Optional


class TestRefused(ValueError):
    """The test cannot run (not found, not approved, unconfirmed side effects)."""

    __test__ = False


def _spec(record: Dict[str, Any]) -> Dict[str, Any]:
    spec = record.get("spec") or {}
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except ValueError:
            spec = {}
    return spec if isinstance(spec, dict) else {}


def _call_error(text: str) -> str:
    """Pull the Tool Service's ``detail`` out of "Tool Service returned 422: {json}"."""
    m = re.match(r"Tool Service returned \d+: (.*)$", text or "", re.S)
    if m:
        try:
            body = json.loads(m.group(1))
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, dict):
                return detail.get("message") or detail.get("error") or json.dumps(detail)
            if detail:
                return str(detail)
        except ValueError:
            pass
    return text or ""


async def run_test(tool_id: Any, arguments: Optional[Dict[str, Any]] = None, example_index: Optional[int] = None,
                   allow_side_effects: bool = False) -> Dict[str, Any]:
    from app.layers.codegen.smoke import _missing_required, values_match
    from app.services.tool_resolver import tool_resolver

    record = await tool_resolver.get_tool(tool_id)
    if not record or record.get("error"):
        raise TestRefused(f"Tool version {tool_id} was not found.")
    name = record.get("name") or ""
    version = record.get("version")
    status = (record.get("status") or "").lower()
    if status not in ("approved", "active"):
        raise TestRefused(f"Version {version} of '{name}' is '{status or 'unknown'}'. Only an approved version can run "
                          f"— approve it first.")
    spec = _spec(record)
    side = spec.get("side_effects") or record.get("side_effects") or "none"
    if side in ("write", "delete") and not allow_side_effects:
        raise TestRefused(f"'{name}' declares '{side}' side effects, so a test run changes real data. Confirm to run "
                          f"it anyway.")
    expected: Any = None
    has_expected = False
    if example_index is not None:
        examples = spec.get("examples") or []
        if example_index < 0 or example_index >= len(examples):
            raise TestRefused(f"'{name}' has no worked example {example_index}.")
        example = examples[example_index] or {}
        if arguments is None:
            arguments = example.get("input") or {}
        if "output" in example:
            expected, has_expected = example["output"], True
    args = dict(arguments or {})
    started = time.monotonic()
    response = await tool_resolver.execute_tool(name, args, version=version)
    base = {"tool_id": tool_id, "tool_name": name, "version": version, "arguments": args,
            "duration_ms": int((time.monotonic() - started) * 1000), "expected": expected}
    if isinstance(response, dict) and response.get("error") and "result" not in response:
        return {**base, "ok": False, "outcome": "call_failed", "error": _call_error(str(response["error"]))}
    result = response.get("result") if isinstance(response, dict) and "result" in response else response
    if isinstance(result, dict) and result.get("status") == "error":
        text = " — ".join(str(result.get(k)) for k in ("error_type", "message", "detail") if result.get(k))
        return {**base, "ok": False, "outcome": "returned_error", "error": text, "result": result}
    data = result.get("data") if isinstance(result, dict) and "data" in result else result
    mismatch = values_match(expected, data) if has_expected else None
    # Required output fields are checked on the data, as the Tool Service does, not on the {status, data} envelope.
    missing = _missing_required(spec.get("output_schema") or record.get("output_schema"), data) or []
    if mismatch or missing:
        return {**base, "ok": False, "outcome": "wrong_output", "result": result, "mismatch": mismatch,
                "missing_fields": list(missing)}
    return {**base, "ok": True, "outcome": "passed" if has_expected else "succeeded", "result": result}
