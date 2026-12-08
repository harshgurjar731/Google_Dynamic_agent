"""The one place that knows template v3 splits controls and KPIs into business and technical.

Every reader goes through it, so planner layers, validation and stats see one flat
list whichever shape a document uses. For v3 controls the level decides ``mandatory``
(business is always enforced). Items are copied, never mutated; business comes first.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

BUSINESS = "business"
TECHNICAL = "technical"
LEVELS = (BUSINESS, TECHNICAL)
SECTIONS = ("controls", "kpis")


def is_leveled(value: Any) -> bool:
    return isinstance(value, dict) and any(k in value for k in LEVELS)


def leveled_with_paths(value: Any, section: str) -> List[Tuple[str, Dict[str, Any]]]:
    if isinstance(value, list):
        # copies, as for the leveled form: callers (context.build) annotate the items they get back
        return [(f"{section}[{i}]", dict(item)) for i, item in enumerate(value) if isinstance(item, dict)]
    if not is_leveled(value):
        return []
    out: List[Tuple[str, Dict[str, Any]]] = []
    for level in LEVELS:
        items = value.get(level)
        if not isinstance(items, list):
            continue
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            copy = dict(item)
            copy["level"] = level
            if section == "controls":
                copy["mandatory"] = level == BUSINESS
            out.append((f"{section}.{level}[{i}]", copy))
    return out


def leveled(value: Any, section: str) -> List[Dict[str, Any]]:
    return [item for _, item in leveled_with_paths(value, section)]
