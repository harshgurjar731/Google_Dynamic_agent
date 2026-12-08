"""R7b: the post-build smoke test and rollback.

A just-built pure version runs through the real execution path
(``tool_resolver.execute_tool``) against its worked examples; a version that is "built
broken" is rejected, which reactivates the previous approved version. Passing the
sandbox is not enough: a version that fails through ``/execute`` would bind to the
workflow and fail on its first run. HTTP and side-effecting code is never smoke-tested
for real; its fixtures are its verification. The comparison mirrors the tool service.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

MAX_SMOKE_EXAMPLES = 3
_ARG_WORDS = ("argument", "parameter", "required", "missing", "typeerror")


def smoke_testable(req: Any) -> bool:
    return getattr(req, "kind", "pure") == "pure" and getattr(req, "side_effects", "none") == "none"


def _is_argument_error(text: Any) -> bool:
    low = str(text or "").lower()
    return any(w in low for w in _ARG_WORDS)


def _decimals(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    text = repr(float(value)) if isinstance(value, float) else str(value)
    if "e" in text.lower():
        return None
    return min(6, len(text.split(".", 1)[1])) if "." in text else 0


def values_match(expected: Any, actual: Any, path: str = "data") -> Optional[str]:
    """``None`` when ``actual`` matches the example, else where and how it differs."""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return None if expected is actual else f"{path}: expected {expected!r}, got {actual!r}"
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        if math.isclose(float(expected), float(actual), rel_tol=1e-6, abs_tol=1e-6):
            return None
        d = _decimals(expected)
        if d is not None and round(float(actual), d) == round(float(expected), d):
            return None
        return f"{path}: expected {expected!r}, got {actual!r}"
    if isinstance(expected, str) and isinstance(actual, str):
        return None if expected.strip() == actual.strip() else f"{path}: expected {expected!r}, got {actual!r}"
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return f"{path}: expected an object, got {type(actual).__name__}"
        for k, v in expected.items():
            if k not in actual:
                return f"{path}.{k}: missing"
            where = values_match(v, actual[k], f"{path}.{k}")
            if where:
                return where
        return None
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            got = f"{len(actual)}" if isinstance(actual, list) else type(actual).__name__
            return f"{path}: expected a list of {len(expected)}, got {got}"
        for i, (e, a) in enumerate(zip(expected, actual)):
            where = values_match(e, a, f"{path}[{i}]")
            if where:
                return where
        return None
    if expected is None:
        return None if actual is None else f"{path}: expected null, got {actual!r}"
    return None if expected == actual else f"{path}: expected {expected!r}, got {actual!r}"


def _missing_required(schema: Optional[Dict[str, Any]], data: Any) -> List[str]:
    if not isinstance(schema, dict) or not isinstance(data, dict):
        return []
    return [r for r in schema.get("required") or [] if r not in data]


def _payload(result: Any) -> Any:
    # `/execute` answers {"result": <activity output>, "tool_name", "version"}; the activity output is the
    # {"status", "data"} envelope, and the Tool Service compares examples against its `data`.
    if isinstance(result, dict) and "result" in result and "data" not in result:
        result = result["result"]
    if isinstance(result, dict) and "data" in result:
        return result["data"]
    return result


def _error_of(result: Any) -> Optional[str]:
    if not isinstance(result, dict):
        return None
    if result.get("error"):
        return str(result["error"])
    inner = _payload(result)
    if isinstance(inner, dict) and str(inner.get("status") or "").lower() == "error":
        return str(inner.get("message") or inner.get("error") or "error")
    if str(result.get("status") or "").lower() == "error":
        return str(result.get("message") or "error")
    return None


async def _execute(build: Dict[str, Any], arguments: Dict[str, Any]) -> Any:
    from app.services.tool_resolver import tool_resolver

    return await tool_resolver.execute_tool(build.get("tool_name") or build.get("name"), arguments,
                                            version=build.get("version"))


async def smoke_test(req: Any, build: Dict[str, Any]) -> List[str]:
    examples = [e for e in (build.get("examples") or getattr(req, "examples", None) or []) if isinstance(e, dict)]
    cases = examples[:MAX_SMOKE_EXAMPLES] or [{"input": {}, "output": None, "_bare": True}]
    problems: List[str] = []
    for i, case in enumerate(cases, 1):
        try:
            result = await _execute(build, case.get("input") or {})
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
        err = _error_of(result)
        label = "the no-argument call" if case.get("_bare") else f"worked example {i}"
        if err:
            if case.get("_bare") and _is_argument_error(err):
                continue  # an argument error proves the version loaded
            inner = _payload(result)
            if isinstance(inner, dict) and str(inner.get("status") or "").lower() == "error":
                problems.append(f"{label}: the activity returned an error — {err[:300]}")
            else:
                problems.append(f"{label}: execution failed — {err[:300]}")
            continue
        data = _payload(result)
        expected = case.get("output")
        if expected is not None:
            where = values_match(expected, data)
            if where:
                problems.append(f"{label}: output differs from the worked example — {where}")
                continue
        missing = _missing_required(getattr(req, "output_schema", None), data)
        if missing:
            problems.append(f"{label}: output is missing required field(s) {', '.join(missing)}")
    return problems


async def must_run(build: Dict[str, Any], inputs: List[Dict[str, Any]]) -> List[str]:
    problems = []
    for i, args in enumerate(inputs or [], 1):
        try:
            result = await _execute(build, args or {})
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
        err = _error_of(result)
        if err:
            problems.append(f"the input that failed before ({i}): it still returns an error — {err[:300]}")
    return problems


async def roll_back(build: Dict[str, Any]) -> str:
    from app.services.tool_resolver import tool_resolver

    tool_id = build.get("tool_id")
    if not tool_id:
        return "nothing to roll back (no version id)"
    res = await tool_resolver.reject_tool(tool_id, reason="built broken: failed its smoke test")
    return str((res or {}).get("message") or (res or {}).get("detail") or "rolled back")
