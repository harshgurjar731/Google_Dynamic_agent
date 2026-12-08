"""The verification ladder, cheapest first, stopping at the first failing rung.

V1 static (ruff format, ruff fix, policy AST rules, `run` shape) → V2 import →
V3 cases → V4 output schema → V5 negative cases → V6 profile (determinism,
HTTP under the stub). V2–V6 come from one sandbox run.
"""
from __future__ import annotations

import ast
import json
import logging
import math
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, Any

import jsonschema

from app.synthesis import policy
from app.synthesis.sandbox import SandboxRun, run_in_sandbox
from app.synthesis.spec import CaseReport, SynthesisSpec, Verdict
from app.synthesis.testplan import EXPECT_ENVELOPE, EXPECT_ERROR, EXPECT_SUCCESS, TestCase, TestPlan

if TYPE_CHECKING:  # pragma: no cover
    from app.synthesis.profiles.base import CodeProfile

logger = logging.getLogger(__name__)

TRANSPORT_ERROR_TYPES = (
    "network_error", "http_error", "parse_error", "empty_response",
    "timeout", "auth_error", "configuration_error",
)
PROSE_WORDS = 6
_STAGE_ORDER = ("contract", "output_schema", "example_mismatch", "negative", "determinism")
_warned_ruff = False


# ── ruff ────────────────────────────────────────────────────────────────


def _ruff_cmd() -> list[str] | None:
    exe = shutil.which("ruff")
    if exe:
        return [exe]
    try:
        import ruff  # noqa: F401

        return [sys.executable, "-m", "ruff"]
    except ImportError:
        return None


def _ruff(args: list[str], code: str, timeout: float = 30) -> tuple[int, str, str]:
    """Run ruff over stdin. Returns (returncode, stdout, stderr); -1 when ruff is missing."""
    global _warned_ruff
    cmd = _ruff_cmd()
    if cmd is None:
        if not _warned_ruff:
            logger.warning("ruff is not installed; lint and format steps are skipped")
            _warned_ruff = True
        return -1, code, ""
    try:
        proc = subprocess.run(
            cmd + args + ["--stdin-filename", "candidate.py", "-"],
            input=code, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("ruff failed to run: %s", e)
        return -1, code, ""
    return proc.returncode, proc.stdout, proc.stderr


# ── V1 static ───────────────────────────────────────────────────────────


def _policy_violation(tree: ast.AST, extra_forbidden: tuple[str, ...] | list[str] = ()) -> str | None:
    extra = set(extra_forbidden or ())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.level or 0) > 0:
            return f"line {node.lineno}: relative imports are not allowed"
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        for name in names:
            root = policy.module_root(name)
            if root in policy.FORBIDDEN_MODULES or root in extra:
                return f"line {node.lineno}: import of '{name}' is forbidden"
            if not policy.is_allowed_module(name):
                return f"line {node.lineno}: '{name}' is not in the allowed imports"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = node.func.id
            if fn in policy.FORBIDDEN_BUILTINS:
                return f"line {node.lineno}: calling {fn}() is forbidden"
            if fn == "getattr" and len(node.args) >= 2 and not isinstance(node.args[1], ast.Constant):
                return f"line {node.lineno}: getattr() with a computed attribute name is forbidden"
        if isinstance(node, ast.Attribute) and node.attr in policy.FORBIDDEN_ATTRIBUTES:
            return f"line {node.lineno}: access to '{node.attr}' is forbidden"
        if isinstance(node, ast.Name) and node.id == "__builtins__":
            return f"line {node.lineno}: access to '__builtins__' is forbidden"
    return None


def _module_level_problem(tree: ast.Module) -> str | None:
    allowed = (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign, ast.FunctionDef,
               ast.AsyncFunctionDef, ast.ClassDef, ast.Pass)
    for i, node in enumerate(tree.body):
        if isinstance(node, allowed):
            continue
        if i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if isinstance(node, ast.If):
            test = ast.unparse(node.test)
            if "__name__" in test:
                return f"line {node.lineno}: Remove the `if __name__ == ...` block — the module is imported, never run."
        return (f"line {node.lineno}: only imports, constants, functions and classes are allowed at module level "
                f"(found {type(node).__name__}); move this into a function.")
    return None


def _run_problem(tree: ast.Module) -> str | None:
    run = None
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "run":
            return "`run` must be a plain function, not async."
        if isinstance(node, ast.FunctionDef) and node.name == "run":
            run = node
    if run is None:
        return "The module must define a top-level function `def run(**kwargs) -> dict`."
    if run.args.kwarg is None:
        return "`run` must accept **kwargs (callers pass optional and extra arguments): `def run(**kwargs) -> dict`."
    return None


def verify_static(code: str, extra_forbidden: tuple[str, ...] | list[str] = ()) -> Verdict:
    rc, formatted, _ = _ruff(["format", "--quiet"], code)
    if rc == 0 and formatted.strip():
        code = formatted
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return Verdict(ok=False, stage="static", fault="code", repaired_code=code,
                       diagnostic=f"SyntaxError: {e.msg} (line {e.lineno}): {(e.text or '').strip()}")
    rc, fixed, _ = _ruff(["check", "--fix", "--select", "F401", "--quiet", "--exit-zero"], code)
    if rc >= 0 and fixed.strip():
        try:
            tree = ast.parse(fixed)
            code = fixed
        except SyntaxError:
            pass
    problem = _module_level_problem(tree) or _policy_violation(tree, extra_forbidden) or _run_problem(tree)
    if problem:
        return Verdict(ok=False, stage="static", fault="code", diagnostic=problem, repaired_code=code)
    rc, out, err = _ruff(["check", "--select", "E9,F63,F7,F82", "--output-format", "concise", "--quiet"], code)
    if rc > 0:
        lines = [ln.replace("candidate.py:", "line ") for ln in (out or err).splitlines() if ln.strip()]
        return Verdict(ok=False, stage="static", fault="code",
                       diagnostic="Lint errors:\n" + "\n".join(lines[:20]), repaired_code=code)
    return Verdict(ok=True, stage="static", repaired_code=code)


# ── comparisons ─────────────────────────────────────────────────────────


def _decimals(x: float) -> int:
    text = repr(float(x))
    if "e" in text or "E" in text or "." not in text:
        return 0
    return min(len(text.split(".", 1)[1].rstrip("0")), 6)


def values_match(expected: Any, actual: Any, path: str = "") -> str | None:
    """None when `actual` satisfies `expected`, else the first difference."""
    where = path or "data"
    if isinstance(expected, bool) or isinstance(actual, bool):
        if expected is actual or (type(expected) is bool and type(actual) is bool and expected == actual):
            return None
        return f"{where}: expected {expected!r}, got {actual!r}"
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        if math.isclose(float(expected), float(actual), rel_tol=1e-6, abs_tol=1e-6):
            return None
        if round(float(actual), _decimals(expected)) == round(float(expected), _decimals(expected)):
            return None
        return f"{where}: expected {expected!r}, got {actual!r}"
    if isinstance(expected, str):
        if not isinstance(actual, str):
            return f"{where}: expected text {expected!r}, got {actual!r}"
        if len(expected.split()) >= PROSE_WORDS:
            return None if actual.strip() else f"{where}: expected text, got an empty string"
        if expected.strip() == actual.strip():
            return None
        return f"{where}: expected {expected!r}, got {actual!r}"
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return f"{where}: expected an object, got {type(actual).__name__}"
        for key, value in expected.items():
            if key not in actual:
                return f"{where}.{key}: missing"
            problem = values_match(value, actual[key], f"{where}.{key}")
            if problem:
                return problem
        return None
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return f"{where}: expected a list, got {type(actual).__name__}"
        if len(expected) != len(actual):
            return f"{where}: expected {len(expected)} item(s), got {len(actual)}"
        for i, (e, a) in enumerate(zip(expected, actual)):
            problem = values_match(e, a, f"{where}[{i}]")
            if problem:
                return problem
        return None
    if expected is None:
        return None if actual is None else f"{where}: expected null, got {actual!r}"
    return None if expected == actual else f"{where}: expected {expected!r}, got {actual!r}"


def validate_against(schema: dict[str, Any] | None, value: Any) -> str | None:
    if not isinstance(schema, dict):
        return None
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as e:
        return f"output_schema is itself invalid: {e.message}"
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(value), key=lambda e: list(e.path))
    if not errors:
        return None
    e = errors[0]
    path = "/".join(str(p) for p in e.path)
    return f"data/{path}: {e.message}" if path else f"data: {e.message}"


# ── V3–V6 judgement ─────────────────────────────────────────────────────


def _envelope_problem(result: Any) -> str | None:
    if not isinstance(result, dict):
        return f"run() must return a dict envelope, got {type(result).__name__}"
    status = result.get("status")
    if status not in ("success", "error"):
        return f"the envelope's status must be 'success' or 'error', got {status!r}"
    if status == "success" and "data" not in result:
        return "a success envelope must include 'data'"
    if status == "error" and not (result.get("message") or result.get("error_type")):
        return "an error envelope must include 'message' or 'error_type'"
    return None


def _short(value: Any, limit: int = 600) -> str:
    try:
        text = json.dumps(value, default=repr, sort_keys=True)
    except (TypeError, ValueError):
        text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


def evaluate_case(spec: SynthesisSpec, case: TestCase, entry: dict[str, Any] | None,
                  allow_transport_errors: bool = False) -> tuple[CaseReport, str | None]:
    report = CaseReport(case_id=case.case_id, origin=case.origin, expectation=case.expect,
                        input=case.kwargs, expected=case.expected)

    def fail(stage: str, detail: str) -> tuple[CaseReport, str]:
        report.ok = False
        report.detail = detail
        return report, stage

    if entry is None:
        return fail("contract", "the case never ran (no result was reported)")
    if entry.get("raised"):
        return fail("contract", f"run() raised {entry.get('exception')}\n{(entry.get('traceback') or '')[-1500:]}")
    if not entry.get("serialisable", True):
        return fail("contract", f"run() returned a value that is not JSON-serialisable: {entry.get('result')}")
    result = entry.get("result")
    report.actual = result
    problem = _envelope_problem(result)
    if problem:
        return fail("contract", problem)
    status = result.get("status")

    if case.expect == EXPECT_ERROR:
        if status != "error":
            return fail("negative", f"expected an error envelope ({case.note}), got status {status!r}")
    elif case.expect == EXPECT_SUCCESS:
        if status == "error":
            transport = result.get("error_type") in TRANSPORT_ERROR_TYPES
            if not (allow_transport_errors and transport and case.origin != "fixture"):
                return fail("contract", f"expected success, got error {result.get('error_type')!r}: {result.get('message')}")
        else:
            problem = validate_against(spec.output_schema, result.get("data"))
            if problem:
                return fail("output_schema", problem)
            if case.expected is not None:
                problem = values_match(case.expected, result.get("data"))
                if problem:
                    return fail("example_mismatch", problem)
    elif case.expect == EXPECT_ENVELOPE and status == "success":
        problem = validate_against(spec.output_schema, result.get("data"))
        if problem:
            return fail("output_schema", problem)

    if case.check_repeat and entry.get("repeat_equal") is False:
        return fail("determinism", f"two runs with the same input differed: {entry.get('repeat_detail')}")
    report.ok = True
    return report, None


def _diagnostic(stage: str, failing: list[CaseReport]) -> str:
    lines = [f"{len(failing)} case(s) failed the '{stage}' check:"]
    for c in failing[:5]:
        lines.append(f"- case {c.case_id} ({c.origin}, expected {c.expectation})")
        lines.append(f"  input: {_short(c.input)}")
        if c.expected is not None:
            lines.append(f"  expected data: {_short(c.expected)}")
        lines.append(f"  actual: {_short(c.actual)}")
        lines.append(f"  problem: {c.detail}")
    if len(failing) > 5:
        lines.append(f"(and {len(failing) - 5} more)")
    return "\n".join(lines)


def judge_run(spec: SynthesisSpec, plan: TestPlan, run: SandboxRun, allow_transport_errors: bool = False) -> Verdict:
    if run.harness_error:
        return Verdict(ok=False, stage="harness", fault="harness", diagnostic=run.harness_error)
    if run.timed_out:
        hung = f" (case {run.hung_case})" if run.hung_case else ""
        return Verdict(ok=False, stage="timeout", fault="code",
                       diagnostic=f"Execution exceeded the time limit{hung}. Look for an infinite loop, "
                                  "unbounded recursion or a blocking call.")
    if run.import_error:
        return Verdict(ok=False, stage="import", fault="code",
                       diagnostic=f"The module failed to import: {run.import_error}\n{run.import_traceback[-3000:]}".strip())
    by_id = run.by_id
    reports: list[CaseReport] = []
    failures: dict[str, list[CaseReport]] = {}
    for case in plan.cases:
        report, stage = evaluate_case(spec, case, by_id.get(case.case_id), allow_transport_errors)
        reports.append(report)
        if stage:
            failures.setdefault(stage, []).append(report)
    for stage in _STAGE_ORDER:
        failing = failures.get(stage)
        if not failing:
            continue
        mismatches = []
        if stage == "example_mismatch":
            mismatches = [{"case_id": c.case_id, "input": c.input, "expected": c.expected,
                           "actual": (c.actual or {}).get("data") if isinstance(c.actual, dict) else c.actual,
                           "detail": c.detail} for c in failing]
        return Verdict(ok=False, stage=stage, fault="code", diagnostic=_diagnostic(stage, failing),
                       cases=reports, mismatches=mismatches)
    return Verdict(ok=True, stage="verified", cases=reports)


def verify_candidate(spec: SynthesisSpec, profile: "CodeProfile", plan: TestPlan, code: str) -> Verdict:
    static = verify_static(code, profile.extra_forbidden_modules(spec))
    if not static.ok:
        return static
    tested = static.repaired_code or code
    cases = [{"id": c.case_id, "input": c.kwargs, "repeat": c.check_repeat} for c in plan.cases]
    run = run_in_sandbox(tested, cases, profile.sandbox_options(spec))
    verdict = judge_run(spec, plan, run, profile.allow_transport_errors(spec))
    verdict.repaired_code = tested
    return verdict
