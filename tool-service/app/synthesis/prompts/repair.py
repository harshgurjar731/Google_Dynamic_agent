"""Repair and fresh-restart prompts.

They name the failed check and quote the evidence in full, so the model fixes
the cause instead of rewriting: "it failed" invites a rewrite that trades one
defect for another; the quoted evidence invites a fix.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.synthesis.prompts import common

if TYPE_CHECKING:  # pragma: no cover
    from app.synthesis.spec import Candidate, SynthesisSpec, Verdict

_GUIDANCE = {
    "static": "The module breaks a structural or policy rule; fix exactly the line named, without restructuring the rest.",
    "import": "The module fails while being imported; something at module level is wrong — an undefined name, a bad import, or code that should live inside a function.",
    "timeout": "A case ran past the time limit; find the loop, recursion or blocking call that does not terminate on that input.",
    "contract": "run() raised, returned something that is not a valid envelope, or returned an error for an input that must succeed; make it handle that input and always return the envelope.",
    "output_schema": "The success data does not match the output schema; return exactly the keys and types the schema declares.",
    "example_mismatch": "The data differs from a worked example; recompute it following the specification and the example's method, including rounding.",
    "negative": "An invalid input was accepted; validate the missing or bad parameter and return a validation_error envelope.",
    "determinism": "Two runs on the same input gave different results; remove randomness, time and any other hidden state.",
}


def _instructions_reminder(spec: "SynthesisSpec") -> str:
    items = common.directives_of(spec)
    if not items:
        return ""
    return (
        "The user's instructions still apply — the corrected module must keep every one of them:\n"
        + "\n".join(f"- {d}" for d in items)
        + "\n\n"
    )


def repair_request(spec: "SynthesisSpec", verdict: "Verdict") -> str:
    stage = verdict.stage or "verification"
    return (
        f"Your module failed verification at the '{stage}' check.\n\n"
        + (verdict.diagnostic or "").strip()
        + "\n\n"
        + (_GUIDANCE.get(stage, "") + "\n\n" if _GUIDANCE.get(stage) else "")
        + "Find the root cause in your code that produces this evidence and fix it there. "
        "Do not special-case the failing inputs and do not change behaviour that already passes.\n\n"
        + _instructions_reminder(spec)
        + "Return the COMPLETE corrected module — every import, helper and run() — with no fences or commentary."
    )


def fresh_summary(candidate: "Candidate") -> str:
    lines = ["Earlier attempts kept failing the same way:"]
    for a in candidate.attempts[-4:]:
        first = next((ln for ln in (a.diagnostic or "").splitlines() if ln.strip()), "")
        lines.append(f"- attempt {a.n}: failed at '{a.stage}' — {first[:200]}")
    lines.append("")
    lines.append(
        "Do not patch a previous version. Re-read the specification and write the module again "
        "from first principles, paying particular attention to what those failures show."
    )
    return "\n".join(lines)
