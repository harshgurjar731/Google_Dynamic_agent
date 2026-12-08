"""Replace resolved vault values with ``[vault:NAME]`` in anything that leaves the
execution path: tool results sent to an LLM, run events, traces and logs.

The motivating case is a tool that echoes its key back, e.g. an error message carrying
the request URL with ``?appid=…``. Values shorter than ``MIN_SCRUB_CHARS`` are left
alone: replacing every "eu" or "1" would corrupt results, and such a value is no secret.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

MIN_SCRUB_CHARS = 6


def _pairs(values: Dict[str, Any]) -> List[Tuple[str, str]]:
    pairs = [(v, f"[vault:{name}]") for name, v in (values or {}).items()
             if isinstance(v, str) and len(v) >= MIN_SCRUB_CHARS]
    pairs.sort(key=lambda p: len(p[0]), reverse=True)  # longest first: a containing value is replaced whole
    return pairs


def _scrub_text(text: str, pairs: List[Tuple[str, str]]) -> str:
    for value, marker in pairs:
        if value in text:
            text = text.replace(value, marker)
    return text


def scrub(obj: Any, values: Dict[str, Any]) -> Any:
    pairs = _pairs(values)
    if not pairs:
        return obj

    def walk(o: Any) -> Any:
        if isinstance(o, str):
            return _scrub_text(o, pairs)
        if isinstance(o, dict):
            return {(walk(k) if isinstance(k, str) else k): walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        if isinstance(o, tuple):
            return tuple(walk(v) for v in o)
        return o

    return walk(obj)
