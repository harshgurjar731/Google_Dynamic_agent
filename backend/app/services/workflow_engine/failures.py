"""Classify a step failure as ``transient``, ``guardrail`` or ``design``.

Each kind has one remedy: transient — wait, retry or use another model, never change
the workflow; guardrail — fix the agent's guardrail; design — Refine with AI. (All 17
failed dry runs of one deployed workflow ended with "The read operation timed out";
the repair loop rewrote three working activities anyway.)
"""
from __future__ import annotations

import re
from typing import Any, Optional

TRANSIENT = "transient"
GUARDRAIL = "guardrail"
DESIGN = "design"

_TRANSIENT = re.compile(
    r"timed out|timeout|read operation"
    r"|connection (?:error|reset|refused|aborted|closed)|connect failed|connecterror"
    r"|remote end closed|server disconnected|remoteprotocolerror"
    r"|temporarily unavailable|service unavailable|bad gateway|gateway time"
    r"|\b(?:429|500|502|503|504|520|522|524|529)\b"
    r"|rate limit|too many requests|overloaded|capacity"
    r"|did not answer|no answer from the model",
    re.I,
)
_OWN_CODE = re.compile(r"execution timed out|sandbox|exceeded the time limit|infinite loop", re.I)
_GUARDRAIL = "blocked by guardrail"


def _text(error: Any) -> str:
    return str(error or "")


def _step_type(step_type: Any) -> str:
    return str(getattr(step_type, "value", step_type) or "").lower()


def is_transient(error: Any, step_type: Optional[Any] = None) -> bool:
    text = _text(error)
    if not text.strip() or _GUARDRAIL in text.lower():
        return False
    if _step_type(step_type) in ("tool", "transform", "condition") and _OWN_CODE.search(text):
        return False
    return bool(_TRANSIENT.search(text))


def kind(error: Any, step_type: Optional[Any] = None) -> str:
    text = _text(error)
    if _GUARDRAIL in text.lower():
        return GUARDRAIL
    if is_transient(text, step_type):
        return TRANSIENT
    return DESIGN


def describe(error: Any) -> str:
    text = _text(error).lower()
    if "429" in text or "rate" in text:
        return "the model service was rate limited"
    if "timed out" in text or "timeout" in text:
        return "the model did not answer in time"
    return "the model service did not respond"
