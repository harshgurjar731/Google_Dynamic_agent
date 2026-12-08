"""Prompt sections shared by the tool and activity profiles.

Built by concatenation (never ``str.format``) so braces in examples need no
escaping. The user's rebuild instructions go in the system prompt, where they
outrank everything else, and are restated in every repair round.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from app.synthesis import policy

if TYPE_CHECKING:  # pragma: no cover
    from app.synthesis.spec import SynthesisSpec
    from app.synthesis.testplan import TestPlan

RULE = "═" * 60


def section(title: str, body: str) -> str:
    return RULE + "\n" + title + "\n" + RULE + "\n" + body.strip() + "\n"


def _j(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=False, default=str)


PRIME_DIRECTIVE = section(
    "PRIME DIRECTIVE",
    """
NEVER fabricate data. Every value in `data` must be computed from the inputs or
read from the real data source named in the specification. No mock values, no
placeholder results, no hardcoded answers that merely match the examples, no
"fallback" data when a call fails — return an error envelope instead.

Output exactly ONE raw Python module: no Markdown fences, no prose before or
after it, no explanation.
""",
)

FILE_STRUCTURE = section(
    "FILE STRUCTURE",
    """
The module contains, in this order and nothing else at module level:
  1. imports;
  2. constants (UPPER_CASE assignments);
  3. private helper functions;
  4. `def run(**kwargs) -> dict:` — the single entry point, which
     • Layer 0: reads and normalises every argument with kwargs.get(...);
     • Layer 1: validates, does the work, and returns the envelope.
No `if __name__ == "__main__":` block, no top-level calls, no print-based
testing, no classes with side effects at import time. The module is imported,
then `run` is called with keyword arguments.
""",
)

ENVELOPE = section(
    "RETURN ENVELOPE",
    """
`run` ALWAYS returns a dict, and never raises.

Success:
  {"status": "success", "data": <result>, "source": "<where the data came from>"}

Error:
  {"status": "error",
   "error_type": "validation_error" | "network_error" | "http_error" | "parse_error"
                 | "empty_response" | "configuration_error" | "unexpected_error",
   "message": "<one sentence a person can act on>",
   "detail": <optional extra context>}

Wrap the body of `run` in try/except Exception and turn anything unexpected into
an "unexpected_error" envelope. Every value must be JSON-serialisable: convert
Decimal to float, datetime/date to ISO strings, sets/tuples to lists.
""",
)

VALIDATION = section(
    "INPUT VALIDATION",
    """
• Read arguments with kwargs.get("name"); never index kwargs directly.
• Check every required parameter first; a missing or empty one returns a
  validation_error naming the parameter.
• Check types explicitly. Test `isinstance(x, bool)` BEFORE int/float, because
  bool is a subclass of int.
• Validate enums, ranges and formats stated in the schema; give the allowed
  values in the message.
• Extra or unknown keyword arguments are ignored, never an error.
""",
)

ROBUSTNESS = section(
    "ROBUSTNESS",
    """
Real inputs are messier than examples. The code must survive:
• optional fields that are absent or None;
• empty lists and empty strings;
• missing keys in nested objects — use .get() with defaults, never bare
  indexing like row["x"] or items[0] without a check;
• division by zero (guard every denominator);
• numbers that arrive as text ("1,250.50", " 42 ") — strip, remove thousands
  separators and currency signs, then convert;
• dates in ISO form with or without time;
• enum values in a different case — compare case-insensitively.
""",
)

HTTP_RULES = section(
    "HTTP RULES",
    """
• Use `requests` with a module constant REQUEST_TIMEOUT (e.g. 15) on every call.
• Pass query values with params=..., never by string concatenation; quote path
  segments with urllib.parse.quote(value, safe="").
• Catch, in this order: requests.exceptions.Timeout → "network_error";
  requests.exceptions.ConnectionError → "network_error";
  requests.exceptions.HTTPError → "http_error"; requests.exceptions.RequestException
  → "network_error".
• Check response.status_code before reading the body; a non-2xx status is an
  "http_error" with the status and a short body excerpt.
• Check the Content-Type before calling .json(); a body that does not parse is
  a "parse_error"; an empty body or empty result list is "empty_response".
• Credentials come ONLY from kwargs["_secrets"] (a dict of name → value). A
  missing credential is a "configuration_error". Never read os.environ, never
  log or return a secret.
""",
)

OUTPUT_ONLY = (
    "Return ONLY the complete Python module — no Markdown fences, no commentary."
)


def imports_section() -> str:
    return section("IMPORTS", policy.render_imports_section())


def directives_of(spec: "SynthesisSpec") -> list[str]:
    fb = spec.feedback or {}
    directives = [d for d in fb.get("directives") or [] if d]
    if directives:
        return directives
    comment = (fb.get("comment") or "").strip()
    return [comment] if comment else []


def user_instructions(spec: "SynthesisSpec") -> str:
    items = directives_of(spec)
    if not items:
        return ""
    lines = [
        "The user asked for this version to be built differently. Every item below",
        "is a requirement; the module is wrong if any one of them is not met.",
        "",
    ]
    lines += [f"[ ] {i}. {d}" for i, d in enumerate(items, 1)]
    fb = spec.feedback or {}
    if fb.get("directives") and (fb.get("comment") or "").strip():
        lines += ["", "The user's own words:", fb["comment"].strip()]
    return section("USER'S INSTRUCTIONS — MANDATORY", "\n".join(lines))


_EXPECT_TEXT = {
    "success": "must return status success",
    "envelope": "must return a well-formed envelope (success or error)",
    "error": "must return an error envelope",
}


def describe_plan(plan: "TestPlan | None") -> str:
    if plan is None or not plan.cases:
        return ""
    lines = ["Your module is imported in a sandbox and run() is called with each input:"]
    for c in plan.cases:
        text = _EXPECT_TEXT.get(c.expect, c.expect)
        if c.expect == "success" and c.expected is not None:
            text += " and data must match the expected values"
        if c.check_repeat:
            text += "; run twice — both results must be identical"
        note = f" ({c.note})" if c.note else ""
        lines.append(f"- {c.case_id}{note}: {text}")
    return section("HOW YOUR CODE IS TESTED", "\n".join(lines))


def industry_lines(spec: "SynthesisSpec") -> list[str]:
    lines: list[str] = []
    for item in spec.industry_knowledge or []:
        head = item.get("title", "")
        meta = ", ".join(x for x in (item.get("category"), item.get("force"), item.get("jurisdiction")) if x)
        if meta:
            head += f" [{meta}]"
        if item.get("as_of"):
            head += f" (as of {item['as_of']})"
        lines.append(f"- {head}: {item.get('body', '').strip()}")
    return lines


def industry_block(spec: "SynthesisSpec") -> str:
    lines = industry_lines(spec)
    if not lines:
        return ""
    return (
        "## Industry knowledge the code must follow\n"
        "Compute with these formulas; enforce MANDATORY rules and thresholds as explicit\n"
        "checks; never do what a PROHIBITED item rules out; use the standards for formats.\n"
        "Where the input schema or a worked example is more specific, they win.\n"
        + "\n".join(lines)
        + "\n"
    )


def feedback_block(feedback: dict[str, Any]) -> str:
    if not feedback:
        return ""
    parts = ["## The previous version failed — fix it"]
    directives = feedback.get("directives") or []
    if directives:
        parts.append("Instructions:\n" + "\n".join(f"- {d}" for d in directives))
    if feedback.get("runtime_error"):
        parts.append("Run-time error:\n" + feedback["runtime_error"])
    if feedback.get("failing_input") is not None:
        parts.append("Failing input (must now succeed):\n" + _j(feedback["failing_input"]))
    if feedback.get("comment"):
        parts.append("The user's words:\n" + feedback["comment"])
    if feedback.get("previous_code"):
        parts.append("Previous code:\n" + feedback["previous_code"])
    return "\n\n".join(parts) + "\n"


def spec_block(spec: "SynthesisSpec") -> str:
    parts = [
        f"## Name\n{spec.name}",
        f"## Purpose\n{spec.description}",
        "## Input schema\n" + _j(spec.input_schema),
    ]
    if spec.output_schema:
        parts.append("## Output schema (the shape of `data`)\n" + _j(spec.output_schema))
    elif spec.expected_output_shape:
        parts.append("## Expected output shape (of `data`)\n" + spec.expected_output_shape)
    if spec.examples:
        ex_lines = []
        for i, ex in enumerate(spec.examples, 1):
            block = f"Example {i}\ninput: {_j(ex.input)}"
            if ex.output is not None:
                block += f"\nexpected_data: {_j(ex.output)}"
            if ex.note:
                block += f"\nhow: {ex.note}"
            ex_lines.append(block)
        parts.append("## Worked examples\n" + "\n\n".join(ex_lines))
    industry = industry_block(spec)
    if industry:
        parts.append(industry.rstrip())
    parts.append("## Data source\n" + (spec.api_details or "No external API. Pure computation over the inputs."))
    for fx in spec.http_fixtures[:1]:
        sample = fx.get("json", fx.get("body", fx.get("text")))
        if sample is not None:
            parts.append("## Sample API response\n" + _j(sample))
    if spec.secrets:
        parts.append("## Credentials\nRead from kwargs[\"_secrets\"]: " + ", ".join(spec.secrets))
    parts.append(f"## Side effects\n{spec.side_effects}")
    fb = feedback_block(spec.feedback)
    if fb:
        parts.append(fb.rstrip())
    return "\n\n".join(parts) + "\n"
