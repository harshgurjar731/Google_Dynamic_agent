"""Governance and guidance checks on an assembled workflow, with no model calls.

Risky agent steps must check their own output or be reviewed by a person;
human-in-the-loop oversight must have a review step; must/avoid guidance must be
followed. Capabilities are matched to steps by id (the topology uses capability ids as
step ids).
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from app.catalog.vocab import COSTLY_REVERSIBILITY, WRITING_AUTHORITIES
from app.services.workflow_engine.models import StepType


def _issue(severity: str, code: str, message: str, step_id: Optional[str] = None,
           field: Optional[str] = None) -> Dict[str, Any]:
    return {"severity": severity, "code": code, "message": message, "step_id": step_id, "field": field}


def _steps(definition: Any) -> List[Any]:
    return list(getattr(definition, "steps", None) or (definition or {}).get("steps") or [])


def _sget(step: Any, key: str) -> Any:
    return step.get(key) if isinstance(step, dict) else getattr(step, key, None)


def _config(step: Any) -> Dict[str, Any]:
    return _sget(step, "config") or {}


def _type(step: Any) -> str:
    t = _sget(step, "type")
    return getattr(t, "value", t) or ""


def _downstream(definition: Any, start: str) -> Set[str]:
    by_id = {_sget(s, "id"): s for s in _steps(definition)}
    seen: Set[str] = set()
    todo = [start]
    while todo:
        sid = todo.pop()
        step = by_id.get(sid)
        if step is None:
            continue
        cfg = _config(step)
        nxt = list(_sget(step, "next_steps") or []) + [cfg.get(k) for k in ("true_step", "false_step",
                                                                            "fallback_step") if cfg.get(k)]
        for n in nxt:
            if n not in seen:
                seen.add(n)
                todo.append(n)
    return seen


def _reviewed(definition: Any, step_id: str) -> bool:
    by_id = {_sget(s, "id"): s for s in _steps(definition)}
    for s in by_id.values():
        if _type(s) == StepType.HUMAN_REVIEW.value and step_id in (_config(s).get("review_of") or []):
            return True
    return any(_type(by_id[d]) == StepType.HUMAN_REVIEW.value for d in _downstream(definition, step_id)
               if d in by_id)


def _arch(obj: Any) -> Dict[str, Any]:
    if obj is None:
        return {}
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    return obj if isinstance(obj, dict) else {}


def governance_issues(spec: Any, definition: Any) -> List[Dict[str, Any]]:
    caps = {c.id: c for c in getattr(spec, "capabilities", None) or []}
    out: List[Dict[str, Any]] = []
    for step in _steps(definition):
        if _type(step) != StepType.AGENT.value:
            continue
        sid = _sget(step, "id")
        runtime = _arch(_config(step).get("archetype"))
        cap = caps.get(sid)
        arch = _arch(getattr(cap, "archetype", None)) if cap is not None else {}
        if not runtime or not arch:
            continue
        reflective = "reflective" in (runtime.get("patterns") or arch.get("patterns") or [])
        reviewed = _reviewed(definition, sid)
        risky = (arch.get("action_authority") in WRITING_AUTHORITIES
                 or arch.get("reversibility") in COSTLY_REVERSIBILITY)
        if risky and not reflective and not reviewed:
            out.append(_issue("error", "governance.unchecked_action",
                              f"'{sid}' writes or has costly mistakes, but neither checks its own output nor is "
                              f"reviewed by a person before the workflow continues.", sid, "config.archetype"))
        oversight = arch.get("oversight") or {}
        if oversight.get("model") == "human_in_the_loop" and not reviewed:
            out.append(_issue("error", "governance.missing_review",
                              f"'{sid}' requires human-in-the-loop oversight, but no review step follows it.", sid,
                              "config.archetype"))
    return out


def _conditions_hold(item: Dict[str, Any]) -> bool:
    return not item.get("conditions") or item.get("applies") == "true"


def guidance_compliance(spec: Any, applied_items: Iterable[Dict[str, Any]],
                        conflicts: Iterable[str] = ()) -> List[Dict[str, Any]]:
    conflict_text = " ".join(conflicts or [])
    out: List[Dict[str, Any]] = []
    caps = [c for c in getattr(spec, "capabilities", None) or [] if c.kind == "agent" and c.archetype]
    for item in applied_items or []:
        if item.get("strength") not in ("must", "avoid") or not item.get("effect") or not _conditions_hold(item):
            continue
        effect = item["effect"]
        for cap in caps:
            arch = _arch(cap.archetype)
            patterns = arch.get("patterns") or []
            problems = []
            want_type = effect.get("archetype.primary_type")
            if want_type and arch.get("primary_type") != want_type:
                problems.append(f"type is {arch.get('primary_type')}, not {want_type}")
            for p in effect.get("archetype.patterns.add") or []:
                if p not in patterns:
                    problems.append(f"lacks {p}")
            for p in effect.get("archetype.patterns.remove") or []:
                if p in patterns:
                    problems.append(f"still has {p}")
            if not problems:
                continue
            deliberate = arch.get("source") == "document" or (cap.name and cap.name in conflict_text) \
                or cap.id in conflict_text
            msg = (f"Guidance {item.get('id')} ({item.get('strength')}: {item.get('title')}) is not followed by "
                   f"'{cap.id}': {'; '.join(problems)}.")
            if deliberate:
                msg += " The process document overrode it deliberately."
            out.append(_issue("warning" if deliberate else "error", "guidance.not_followed", msg, cap.id,
                              "config.archetype"))
    return out
