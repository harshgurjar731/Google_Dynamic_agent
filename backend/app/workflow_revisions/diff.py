"""Semantic diff between two workflow definitions (what a revision proposal shows).

Steps by id, edges as pairs, config by key, inputs by name. A text diff of the JSON
would bury a moved step under reordered keys.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Set, Tuple

_STEP_FIELDS = ("type", "tier", "description", "parallel_group")


def _plain(definition: Any) -> Dict[str, Any]:
    dump = getattr(definition, "model_dump", None)
    return dump(mode="json") if callable(dump) else dict(definition or {})


def _steps(d: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {s["id"]: s for s in d.get("steps") or [] if isinstance(s, dict) and s.get("id")}


def _edges(definition: Dict[str, Any]) -> Set[Tuple[str, str]]:
    out: Set[Tuple[str, str]] = set()
    for s in _steps(definition).values():
        for n in s.get("next_steps") or []:
            out.add((s["id"], n))
        cfg = s.get("config") or {}
        for key in ("true_step", "false_step"):
            if cfg.get(key):
                out.add((s["id"], cfg[key]))
    return out


def _short(value: Any, limit: int = 240) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = value if isinstance(value, str) else json.dumps(value, default=str, sort_keys=True)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _step_changes(before: Dict[str, Any], after: Dict[str, Any]) -> List[Dict[str, Any]]:
    changes: List[Dict[str, Any]] = []
    for f in _STEP_FIELDS:
        if before.get(f) != after.get(f):
            changes.append({"field": f, "before": _short(before.get(f)), "after": _short(after.get(f))})
    if sorted(before.get("next_steps") or []) != sorted(after.get("next_steps") or []):
        changes.append({"field": "next_steps", "before": sorted(before.get("next_steps") or []),
                        "after": sorted(after.get("next_steps") or [])})
    bc, ac = before.get("config") or {}, after.get("config") or {}
    for key in sorted(set(bc) | set(ac)):
        if json.dumps(bc.get(key), sort_keys=True, default=str) != json.dumps(ac.get(key), sort_keys=True, default=str):
            changes.append({"field": f"config.{key}", "before": _short(bc.get(key)), "after": _short(ac.get(key))})
    return changes


def diff_definitions(before: Any, after: Any) -> Dict[str, Any]:
    b, a = _plain(before), _plain(after)
    bs, as_ = _steps(b), _steps(a)
    added = [sid for sid in as_ if sid not in bs]
    removed = [sid for sid in bs if sid not in as_]
    modified = []
    for sid in as_:
        if sid in bs:
            ch = _step_changes(bs[sid], as_[sid])
            if ch:
                modified.append({"step_id": sid, "changes": ch})
    be, ae = _edges(b), _edges(a)
    edges_added = sorted([list(e) for e in ae - be])
    edges_removed = sorted([list(e) for e in be - ae])
    bi = {f.get("name"): f for f in b.get("input_schema") or [] if isinstance(f, dict)}
    ai = {f.get("name"): f for f in a.get("input_schema") or [] if isinstance(f, dict)}
    inputs = {"added": [n for n in ai if n not in bi], "removed": [n for n in bi if n not in ai],
              "modified": [n for n in ai if n in bi and json.dumps(ai[n], sort_keys=True, default=str)
                           != json.dumps(bi[n], sort_keys=True, default=str)]}
    entry = {"before": b.get("entry_step"), "after": a.get("entry_step")}
    description = {"before": b.get("description") or "", "after": a.get("description") or ""}
    changed = bool(added or removed or modified or edges_added or edges_removed or entry["before"] != entry["after"]
                   or description["before"] != description["after"] or any(inputs.values()))
    return {
        "steps_added": added, "steps_removed": removed, "steps_modified": modified,
        "edges_added": edges_added, "edges_removed": edges_removed,
        "entry_step": entry, "description": description, "inputs": inputs, "changed": changed,
        "stats": {"added": len(added), "removed": len(removed), "modified": len(modified),
                  "edges": len(edges_added) + len(edges_removed),
                  "inputs": sum(len(v) for v in inputs.values())},
    }
