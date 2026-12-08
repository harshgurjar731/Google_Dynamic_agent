"""Codegen prompts for agent tools: code an LLM agent calls with arguments it wrote."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.synthesis.prompts import common

if TYPE_CHECKING:  # pragma: no cover
    from app.synthesis.spec import SynthesisSpec
    from app.synthesis.testplan import TestPlan

_AUDIENCE = common.section(
    "WHO CALLS THIS",
    """
An AI agent calls this tool with arguments it wrote itself. Expect loose input:
numbers as strings ("42", "1,250.50"), booleans as "true"/"false"/"yes"/"no",
stray whitespace, enum values in any case. Normalise all of that in Layer 0.
When a value is genuinely ambiguous, do not guess: return a validation_error
whose message tells the agent exactly what to send instead.

The agent answers the user from `data`, so make it self-explanatory: clear key
names, units stated, and no bare unlabeled numbers.
""",
)


def system_prompt(spec: "SynthesisSpec", plan: "TestPlan | None" = None) -> str:
    parts = [
        "You write a sandboxed tool function for an AI agent platform: one Python "
        "module that the platform imports and calls as run(**kwargs).\n",
        common.PRIME_DIRECTIVE,
        common.user_instructions(spec),
        _AUDIENCE,
        common.describe_plan(plan),
        common.FILE_STRUCTURE,
        common.ENVELOPE,
        common.VALIDATION,
        common.ROBUSTNESS,
    ]
    if spec.kind == "http":
        parts.append(common.HTTP_RULES)
    parts.append(common.imports_section())
    return "\n".join(p for p in parts if p)


def user_prompt(spec: "SynthesisSpec") -> str:
    return (
        "Implement this agent tool as a Python module with `def run(**kwargs) -> dict`.\n\n"
        + common.spec_block(spec)
        + "\n"
        + common.OUTPUT_ONLY
    )
