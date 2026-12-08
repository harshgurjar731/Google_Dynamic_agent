"""A labelled, model-written stand-in answer when an agent tool fails at run time.

Opt-in (TOOL_RUNTIME_FALLBACK, checked by the caller) and never used for
activities. The caller wraps the answer in a "status": "degraded" envelope; it
used to be returned as if the tool had succeeded.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from app import llm

logger = logging.getLogger(__name__)

FALLBACK_SYSTEM_PROMPT = """A tool an AI agent called has failed. Answer what the tool would have answered, as well as you can, from general knowledge only.

Rules:
- Return ONLY a JSON object. Include a "caveat" field that says plainly this answer was not produced by the tool and may be wrong or out of date.
- Never present a guess about live, current or private data (prices, weather, account balances, records in someone's systems) as fact. Say it is unknown instead.
- Keep the answer short and in the shape the tool's description suggests.
"""


def llm_fallback(tool_name: str, description: str, arguments: dict[str, Any], original_error: str) -> dict[str, Any]:
    try:
        args_text = json.dumps(arguments, default=str, ensure_ascii=False)[:3000]
        user = (
            f"Tool: {tool_name}\n"
            f"Description: {description}\n"
            f"Arguments: {args_text}\n"
            f"The tool failed with: {str(original_error)[:500]}"
        )
        data, _model = llm.complete_json("runtime_fallback", [
            {"role": "system", "content": FALLBACK_SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ])
        return data if isinstance(data, dict) else {"result": data}
    except Exception as e:  # noqa: BLE001 — never raises
        logger.warning("runtime fallback for %s failed: %s", tool_name, e)
        return {"error": f"fallback unavailable: {e}"}
