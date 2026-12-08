"""Specs and candidate code shared by the tests: the GST activity (the same as the golden eval) with deliberately
broken variants, and a word-count agent tool. Plain data; nothing here calls a model."""
from __future__ import annotations

import copy
from typing import Any

from app.synthesis.spec import SynthesisSpec

GST_SPEC: dict[str, Any] = {
    "name": "apply_gst",
    "description": "Apply Goods and Services Tax to an invoice subtotal and return the tax and the grand total, "
                   "both rounded to 2 decimal places.",
    "purpose": "activity",
    "kind": "pure",
    "api_details": "No external API. Pure computation over the inputs.",
    "input_schema": {
        "type": "object",
        "properties": {
            "subtotal": {"type": "number", "minimum": 0, "description": "Invoice subtotal before tax."},
            "gst_rate": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.18,
                         "description": "GST rate as a fraction (default 0.18)."},
        },
        "required": ["subtotal"],
    },
    "output_schema": {
        "type": "object",
        "properties": {"gst_amount": {"type": "number"}, "grand_total": {"type": "number"}},
        "required": ["gst_amount", "grand_total"],
    },
    "examples": [
        {"input": {"subtotal": 100}, "output": {"gst_amount": 18.0, "grand_total": 118.0}},
        {"input": {"subtotal": 250.5}, "output": {"gst_amount": 45.09, "grand_total": 295.59}},
    ],
}


def gst_spec(**overrides: Any) -> SynthesisSpec:
    raw = copy.deepcopy(GST_SPEC)
    raw.update(overrides)
    return SynthesisSpec.from_request(**raw)


GOOD_GST = '''"""Apply GST to a subtotal."""
DEFAULT_RATE = 0.18


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(",", "").lstrip("$£€₹")
        try:
            return float(text)
        except ValueError:
            return None
    return None


def run(**kwargs) -> dict:
    try:
        raw = kwargs.get("subtotal")
        if raw is None or raw == "":
            return {"status": "error", "error_type": "validation_error", "message": "subtotal is required"}
        subtotal = _number(raw)
        if subtotal is None or subtotal < 0:
            return {"status": "error", "error_type": "validation_error",
                    "message": "subtotal must be a non-negative number"}
        rate = kwargs.get("gst_rate")
        rate = DEFAULT_RATE if rate is None else _number(rate)
        if rate is None or not 0 <= rate <= 1:
            return {"status": "error", "error_type": "validation_error",
                    "message": "gst_rate must be a fraction between 0 and 1"}
        gst = round(subtotal * rate, 2)
        return {"status": "success", "data": {"gst_amount": gst, "grand_total": round(subtotal + gst, 2)},
                "source": "computed"}
    except Exception as exc:
        return {"status": "error", "error_type": "unexpected_error", "message": str(exc)}
'''

WRONG_RATE_GST = GOOD_GST.replace("DEFAULT_RATE = 0.18", "DEFAULT_RATE = 0.15")

ALWAYS_REJECTS = '''def run(**kwargs) -> dict:
    return {"status": "error", "error_type": "validation_error", "message": "invalid input"}
'''

BROKEN_IMPORT = GOOD_GST.replace('DEFAULT_RATE = 0.18', 'DEFAULT_RATE = UNDEFINED_RATE')

WRONG_SHAPE_GST = GOOD_GST.replace('"grand_total": round(', '"total": round(')

UNUSED_IMPORT_GST = "import json\nimport statistics\n" + GOOD_GST


TOOL_SPEC: dict[str, Any] = {
    "name": "word_count",
    "description": "Count the words and characters in a piece of text.",
    "purpose": "tool",
    "kind": "pure",
    "api_details": "No external API. Pure computation over the inputs.",
    "parameters": {"text": {"type": "string", "description": "The text to count."}},
    "required": ["text"],
    "output_schema": {
        "type": "object",
        "properties": {"words": {"type": "integer"}, "characters": {"type": "integer"}},
        "required": ["words", "characters"],
    },
}

GOOD_WORD_COUNT = '''"""Count words and characters."""


def run(**kwargs) -> dict:
    try:
        text = kwargs.get("text")
        if text is None:
            return {"status": "error", "error_type": "validation_error", "message": "text is required"}
        if not isinstance(text, str):
            text = str(text)
        return {"status": "success", "data": {"words": len(text.split()), "characters": len(text)},
                "source": "computed"}
    except Exception as exc:
        return {"status": "error", "error_type": "unexpected_error", "message": str(exc)}
'''
