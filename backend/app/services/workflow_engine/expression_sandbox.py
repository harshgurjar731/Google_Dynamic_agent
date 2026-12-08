"""The one definition of the restricted Python that condition and transform steps run in.

The runner (``step_runners``), plan validation (``validation``) and the planner
prompts (``prompts_decisions``) all read the names here, so code the planner writes
is code the runner accepts.

This is not a security sandbox against hostile code: it restricts names and
builtins for planner-written code only. Transforms run with ONE dict as globals
and locals, so a name bound by a statement is visible inside a later comprehension.
"""
from __future__ import annotations

import ast
import builtins
import json
import re
from typing import Any, Dict, Iterable, Optional, Set


class SandboxError(ValueError):
    pass


SAFE_BUILTIN_NAMES = (
    "str", "int", "float", "bool", "list", "dict", "tuple", "set", "len", "round", "min", "max", "abs", "sum",
    "sorted", "reversed", "enumerate", "zip", "range", "any", "all", "isinstance", "map", "filter",
)
SAFE_BUILTINS: Dict[str, Any] = {name: getattr(builtins, name) for name in SAFE_BUILTIN_NAMES}

CONDITION_CONSTANTS: Dict[str, Any] = {"true": True, "false": False, "null": None,
                                       "True": True, "False": False, "None": None}

TRANSFORM_NAMES = ("variables", "output", "json")

TRANSFORM_CONTRACT = (
    "TRANSFORM CODE CONTRACT (transform steps, config.transform_code):\n"
    "- `variables` is a dict holding every workflow variable; the output of an earlier step is at "
    "variables['step_<id>_output'].\n"
    "- Records are already dicts and lists (JSON strings are parsed for you); do not json.loads them.\n"
    "- Write ONE Python expression whose value is the step output, OR statements that assign the result to "
    "`output` (a dict).\n"
    "- Available: " + ", ".join(SAFE_BUILTIN_NAMES) + ", plus json (dumps/loads).\n"
    "- No imports, no dunder names, no lambda, no def/class, no global/nonlocal, no await."
)

CONDITION_CONTRACT = (
    "CONDITION EXPRESSION CONTRACT (condition steps, config.expression):\n"
    "- ONE boolean Python expression.\n"
    "- Reference workflow values as {{variable}} or {{step_<id>_output.field}}; each reference is substituted as a "
    "Python literal before evaluation (missing -> None, true/false -> True/False, numbers as numbers, text quoted).\n"
    "- Allowed: comparisons, in / not in, and / or / not, true/false/null, and the builtins "
    + ", ".join(SAFE_BUILTIN_NAMES) + ".\n"
    "- No imports, no assignments, no bare variable names."
)


class _Json:
    """``json`` for transforms; ``loads`` returns dicts and lists unchanged."""

    dumps = staticmethod(json.dumps)

    @staticmethod
    def loads(value: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(value, (dict, list)):
            return value
        return json.loads(value, *args, **kwargs)


def structured(variables: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Parse JSON-encoded record and list strings, one level deep."""
    out: Dict[str, Any] = {}
    for key, value in (variables or {}).items():
        if isinstance(value, str):
            text = value.strip()
            if (text.startswith("{") and text.endswith("}")) or (text.startswith("[") and text.endswith("]")):
                try:
                    out[key] = json.loads(text)
                    continue
                except ValueError:
                    pass
        out[key] = value
    return out


def _transform_scope(variables: Optional[Dict[str, Any]], output: Any) -> Dict[str, Any]:
    return {"__builtins__": SAFE_BUILTINS, "json": _Json, "variables": structured(variables), "output": output}


def run_transform(code: str, variables: Optional[Dict[str, Any]], output: Any = None) -> Any:
    scope = _transform_scope(variables, output)
    try:
        tree = ast.parse(code, mode="eval")
    except SyntaxError:
        exec(compile(code, "<transform>", "exec"), scope, scope)  # noqa: S102 - restricted builtins
        return scope.get("output")
    return eval(compile(tree, "<transform>", "eval"), scope, scope)  # noqa: S307


def eval_condition(expression: str) -> Any:
    scope = {"__builtins__": SAFE_BUILTINS, **CONDITION_CONSTANTS}
    return eval(compile(expression, "<condition>", "eval"), scope, scope)  # noqa: S307


# --------------------------------------------------------------------------- static checks
_FORBIDDEN_NODES = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Lambda, ast.ClassDef,
                    ast.AsyncFunctionDef, ast.Await)


def _forbidden(tree: ast.AST) -> Optional[str]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return "imports are not allowed"
        if isinstance(node, _FORBIDDEN_NODES):
            return f"'{type(node).__name__.lower()}' is not allowed"
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            return f"dunder attribute '{node.attr}' is not allowed"
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            return f"dunder name '{node.id}' is not allowed"
    return None


def _bound_names(tree: ast.AST) -> Set[str]:
    bound: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.FunctionDef):
            bound.add(node.name)
            for a in node.args.args + node.args.kwonlyargs + node.args.posonlyargs:
                bound.add(a.arg)
            if node.args.vararg:
                bound.add(node.args.vararg.arg)
            if node.args.kwarg:
                bound.add(node.args.kwarg.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
    return bound


def _unknown_names(tree: ast.AST, allowed: Iterable[str]) -> list:
    known = set(allowed) | _bound_names(tree)
    seen = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in known and node.id not in seen:
            seen.append(node.id)
    return seen


def check_transform(code: Optional[str]) -> Optional[str]:
    if not code or not str(code).strip():
        return "transform code is empty"
    code = str(code)
    is_expression = True
    try:
        tree = ast.parse(code, mode="eval")
    except SyntaxError:
        is_expression = False
        try:
            tree = ast.parse(code, mode="exec")
        except SyntaxError as exc:
            return f"syntax error on line {exc.lineno}: {exc.msg}"
    problem = _forbidden(tree)
    if problem:
        return problem
    unknown = _unknown_names(tree, set(SAFE_BUILTIN_NAMES) | set(TRANSFORM_NAMES))
    if unknown:
        return (f"uses '{unknown[0]}', which the sandbox does not have (available: "
                f"{', '.join(SAFE_BUILTIN_NAMES)}, json, variables)")
    if not is_expression and "output" not in _bound_names(tree):
        return "statements must assign the result to `output` (or write one expression)"
    return None


_REF = re.compile(r"\{\{[^{}]*\}\}")


def check_condition(expression: Optional[str]) -> Optional[str]:
    if not expression or not str(expression).strip():
        return "the expression is empty"
    text = _REF.sub("0", str(expression))
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except SyntaxError as exc:
        return f"not a single Python expression: {exc.msg}"
    problem = _forbidden(tree)
    if problem:
        return problem
    unknown = _unknown_names(tree, set(SAFE_BUILTIN_NAMES) | set(CONDITION_CONSTANTS))
    if unknown:
        return f"uses '{unknown[0]}' — reference workflow values as {{{{name}}}} so they are substituted before evaluation"
    return None
